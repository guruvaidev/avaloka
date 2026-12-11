"""Training as a KubeRay RayJob on the shared cluster (submit-only).

The trainer used to call the Ray dashboard's job API and then block the Celery
worker for up to twelve hours waiting for the result. Here a training run is a
RayJob custom resource with ``clusterSelector`` pointing at the one shared
RayCluster: no cluster per job, no dashboard address, no public IP, and nothing
waits -- ``app/infra/training_tasks.poll_training_job`` reads the CR's status
on a countdown chain and collects the result from the submitter's logs.

Nothing secret is rendered into the CR: the shared Ray pods already carry the
named platform keys (deploy/helm/ray/raycluster.yaml); the job's env holds URIs
and hyperparameters only. No cloud SDK; kubectl through the existing runner.

Two things the first live run on KubeRay 1.6.2 (kind, 2026-11-28) taught:

* A RayJob with ``shutdownAfterJobFinishes: false`` may not carry
  ``ttlSecondsAfterFinished`` -- the operator refuses the CR at validation
  (``jobDeploymentStatus: ValidationFailed``) and nothing is ever submitted.
  The rule is as old as KubeRay 1.4. Finished CRs are removed by
  ``ray_reaper.reap_orphan_ray`` (hourly) instead.
* KubeRay runs ``ray job submit`` from its own submitter pod, which carries only
  the batch Job's labels. The chart's NetworkPolicy around the Ray pods
  (deploy/helm/avaloka/templates/ray-networkpolicy.yaml) admits named clients
  only, so an unlabelled submitter cannot reach the head and the job retries
  until it fails. The manifest therefore gives the submitter a pod template
  with ``SUBMITTER_LABELS``, which that policy admits, and the shared cluster's
  own image (the operator cannot derive one when there is no ``rayClusterSpec``).
  KubeRay 1.6 still injects ``RAY_AUTH_MODE`` / ``RAY_AUTH_TOKEN`` into a
  templated submitter, from the cluster's ``authOptions``.
"""
from __future__ import annotations

import json
import os
import re
from typing import Any, Dict, Optional, Tuple

import yaml

SHARED_RAY_CLUSTER = os.getenv("RAY_CLUSTER_NAME", "avaloka-raycluster")
RAY_NAMESPACE = os.getenv("MTA_RAY_NAMESPACE", os.getenv("RAY_NAMESPACE", "default"))
#: Labels on the RayJob's submitter pod. The chart's Ray NetworkPolicy admits
#: ``avaloka.ai/role: rayjob-submitter``; tests/test_mlflow_ray_auth.py pins the
#: two to each other.
SUBMITTER_LABELS = {"app.kubernetes.io/part-of": "avaloka", "avaloka.ai/role": "rayjob-submitter"}
RESULT_BLOCK = re.compile(r"```json\s*(.*?)\s*```", re.DOTALL)
TERMINAL = {"SUCCEEDED", "FAILED", "STOPPED", "TERMINATED"}
#: Keys a job env may carry into the CR. Anything else (a credential by mistake) is dropped.
_FORBIDDEN_ENV = re.compile(r"(SECRET|PASSWORD|TOKEN|CREDENTIALS|_KEY$|SERVICE_ACCOUNT_JSON)", re.I)


def job_name(task_id: str) -> str:
    return f"avaloka-train-{re.sub(r'[^a-z0-9]', '', str(task_id).lower())[:12]}"


def scrub_env(env: Dict[str, str]) -> Dict[str, str]:
    """Only non-secret settings travel in the CR; secrets reach the pods from the cluster's own Secret refs."""
    return {k: str(v) for k, v in env.items() if not _FORBIDDEN_ENV.search(k) and v is not None}


def shared_cluster_head_image(namespace: str = RAY_NAMESPACE, cluster: str = SHARED_RAY_CLUSTER, *,
                              k8s: Any = None) -> str:
    """The image the shared RayCluster's head runs: the submitter runs the same one.

    Read from the CR rather than from AVALOKA_RAY_IMAGE because the worker that
    submits may not carry the variable the provisioner applied the cluster with.
    """
    if k8s is None:
        from app.infra.ray_reaper import K8s
        k8s = K8s()
    for item in k8s.list_ray("rayclusters", namespace):
        if item.get("metadata", {}).get("name") != cluster:
            continue
        containers = (((item.get("spec") or {}).get("headGroupSpec") or {}).get("template") or {}) \
            .get("spec", {}).get("containers") or []
        image = (containers[0].get("image") or "").strip() if containers else ""
        if image:
            return image
        raise RuntimeError(f"RayCluster {namespace}/{cluster} names no head image; cannot run a job submitter")
    raise RuntimeError(f"RayCluster {namespace}/{cluster} not found; cannot run a job submitter")


def training_rayjob_manifest(name: str, *, entrypoint: str, env: Dict[str, str], job_id: Optional[str] = None,
                             namespace: str = RAY_NAMESPACE, cluster: str = SHARED_RAY_CLUSTER,
                             use_gpu: bool = False, submitter_image: Optional[str] = None) -> Dict[str, Any]:
    """A RayJob bound to the shared cluster; the cluster outlives the job.

    ``submitter_image`` is the image KubeRay's submitter pod runs ``ray job
    submit`` from -- the shared cluster's own (shared_cluster_head_image()).
    """
    spec: Dict[str, Any] = {
        "entrypoint": entrypoint,
        "clusterSelector": {"ray.io/cluster": cluster},
        # The cluster is shared: never shut it down with the job. No
        # ttlSecondsAfterFinished: KubeRay refuses it together with
        # shutdownAfterJobFinishes=false (see the module docstring); finished CRs
        # are removed by ray_reaper.reap_orphan_ray.
        "shutdownAfterJobFinishes": False,
        "submissionMode": "K8sJobMode",
        "runtimeEnvYAML": yaml.safe_dump({"env_vars": scrub_env(env)}, sort_keys=True),
    }
    if use_gpu:
        spec["entrypointNumGpus"] = 1   # GPU only when the plan asked for it (R4)
    labels = {"app.kubernetes.io/part-of": "avaloka", "avaloka.ai/kind": "training"}
    if job_id:
        labels["avaloka.ai/ml-job"] = str(job_id)
    if submitter_image:
        # Labelled so the chart's Ray NetworkPolicy admits it; KubeRay fills in
        # the `ray job submit` command and the auth token itself.
        # A bare name is a side-loaded image: ":latest" would otherwise be pulled.
        local = {} if "/" in submitter_image else {"imagePullPolicy": "IfNotPresent"}
        spec["submitterPodTemplate"] = {
            "metadata": {"labels": {**labels, **SUBMITTER_LABELS}},
            "spec": {
                "restartPolicy": "Never",
                "containers": [{
                    "name": "ray-job-submitter",
                    "image": submitter_image,
                    **local,
                    "resources": {"requests": {"cpu": "100m", "memory": "256Mi"},
                                  "limits": {"cpu": "1", "memory": "1Gi"}},
                }],
            },
        }
    return {"apiVersion": "ray.io/v1", "kind": "RayJob",
            "metadata": {"name": name, "namespace": namespace, "labels": labels},
            "spec": spec}


def submit(manifest: Dict[str, Any], *, apply=None) -> str:
    """kubectl apply the CR; returns the job name."""
    if apply is None:
        from app.infra.ray_job_runner import apply_yaml_text
        apply = apply_yaml_text
    apply(yaml.safe_dump(manifest, sort_keys=False), namespace=manifest["metadata"]["namespace"])
    return manifest["metadata"]["name"]


def status(name: str, namespace: str = RAY_NAMESPACE, *, get=None) -> Tuple[Optional[str], Optional[str], Optional[str], Optional[str]]:
    """(jobStatus, jobDeploymentStatus, startTime, endTime) of the CR."""
    if get is None:
        from app.infra.ray_job_runner import get_rayjob_json
        get = get_rayjob_json
    from app.infra.ray_job_runner import _rayjob_status_fields
    return _rayjob_status_fields(get(name, namespace))


def is_terminal(job_status: Optional[str]) -> bool:
    return bool(job_status) and str(job_status).upper() in TERMINAL


def result_from_logs(logs: str) -> Optional[Dict[str, Any]]:
    """The training job prints its result as a ```json block (ray_job.py); the last one wins."""
    blocks = RESULT_BLOCK.findall(logs or "")
    for block in reversed(blocks):
        try:
            data = json.loads(block)
        except json.JSONDecodeError:
            continue
        if isinstance(data, dict):
            return data
    return None


def fetch_logs(name: str, namespace: str = RAY_NAMESPACE, *, fetch=None) -> str:
    if fetch is None:
        from app.infra.ray_job_runner import fetch_rayjob_logs
        fetch = fetch_rayjob_logs
    return fetch(name, namespace)


def delete(name: str, namespace: str = RAY_NAMESPACE, *, kubectl=None) -> bool:
    if kubectl is None:
        from app.infra.ray_job_runner import _kubectl
        kubectl = _kubectl
    rc, _, _ = kubectl("delete", "rayjob", name, "-n", namespace, "--ignore-not-found", timeout_s=60)
    return rc == 0


def backoff_s(attempt: int, first: int = 15, cap: int = 60) -> int:
    """15, 30, 60, 60, ... seconds between status polls."""
    return int(min(cap, first * (2 ** max(0, attempt))))
