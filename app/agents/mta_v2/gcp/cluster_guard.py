"""Cost guards for the per-job RayCluster path (the opt-in legacy provisioner).

That path creates one RayCluster (in its own ``ray-trainer-*`` or
``ray-inference-*`` namespace) per training or batch-inference job on a separate
GKE cluster. Nothing in the shared-cluster path covers it, and a cluster that
nobody deletes bills for as long as it exists: one that could not pull its image
ran for 33 days. Three controls live here, each configurable and each pure enough
to test with a faked Kubernetes client:

``enforce_caps``   refuse to create a cluster past RAY_MAX_CLUSTERS_PER_USER /
                   RAY_MAX_CLUSTERS_TOTAL, with a message naming what is running.
``stamp``          the labels and annotations every cluster is created with, so the
                   reaper can tell whose it is and when it expires.
``reap``           delete clusters past their expiry, past RAY_CLUSTER_MAX_AGE_H,
                   or with a pod stuck pulling its image for RAY_CLUSTER_STUCK_MINUTES.
                   Report-only unless dry_run is switched off.

Clusters created before this module existed carry no labels. They are found by
their namespace name, so the reaper also collects a leftover like the one that
prompted this module.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from kubernetes import client

logger = logging.getLogger(__name__)

MANAGED_BY_LABEL = "avaloka.io/managed-by"
MANAGED_BY_VALUE = "avaloka-trainer"
USER_HASH_LABEL = "avaloka.io/user-hash"
EXPIRES_AT_ANNOTATION = "avaloka.io/expires-at"
TASK_ID_ANNOTATION = "avaloka.io/task-id"
LEGACY_NAMESPACE_RE = re.compile(r"^(ray-trainer-|ray-inference-)")
IMAGE_PULL_REASONS = ("ImagePullBackOff", "ErrImagePull", "InvalidImageName", "ErrImageNeverPull")


class RayClusterLimitReached(RuntimeError):
    """Creating another per-job RayCluster would exceed a configured cap."""


def _int_env(name: str, default: int) -> int:
    try:
        return int(os.getenv(name, str(default)))
    except ValueError:
        return default


def max_per_user() -> int:
    return _int_env("RAY_MAX_CLUSTERS_PER_USER", 2)


def max_total() -> int:
    return _int_env("RAY_MAX_CLUSTERS_TOTAL", 6)


def max_age_h() -> float:
    return float(os.getenv("RAY_CLUSTER_MAX_AGE_H", "24"))


def stuck_minutes() -> float:
    return float(os.getenv("RAY_CLUSTER_STUCK_MINUTES", "20"))


def ttl_s() -> int:
    """Grace after a job ends before its cluster expires (dashboard stays reachable)."""
    return _int_env("RAY_CLUSTER_TTL_SECONDS", 1800)


def reaper_dry_run() -> bool:
    """Report-only unless the operator has seen the reports and set it to 0."""
    return os.getenv("RAY_LEGACY_REAPER_DRY_RUN", "1").strip().lower() not in {"0", "false", "no"}


def user_hash(user_id: str) -> str:
    return hashlib.sha256(str(user_id).encode()).hexdigest()[:12]


def stamp(user_id: str, task_id: str) -> Dict[str, Dict[str, str]]:
    """Labels and annotations for a new cluster (the raw user id never becomes a label)."""
    return {
        "labels": {MANAGED_BY_LABEL: MANAGED_BY_VALUE, USER_HASH_LABEL: user_hash(user_id)},
        "annotations": {TASK_ID_ANNOTATION: task_id},
    }


def _now() -> datetime:
    return datetime.now(timezone.utc)


def _parse(ts: Any) -> Optional[datetime]:
    if ts is None:
        return None
    if isinstance(ts, datetime):
        return ts if ts.tzinfo else ts.replace(tzinfo=timezone.utc)
    try:
        return datetime.fromisoformat(str(ts).replace("Z", "+00:00"))
    except ValueError:
        return None


def list_clusters(api_client: client.ApiClient) -> List[Dict[str, Any]]:
    """Every RayCluster this path owns: labelled ones plus unlabelled legacy-namespace ones."""
    out = client.CustomObjectsApi(api_client).list_cluster_custom_object("ray.io", "v1", "rayclusters")
    owned = []
    for rc in out.get("items", []):
        meta = rc.get("metadata") or {}
        labelled = (meta.get("labels") or {}).get(MANAGED_BY_LABEL) == MANAGED_BY_VALUE
        if labelled or LEGACY_NAMESPACE_RE.match(str(meta.get("namespace") or "")):
            owned.append(rc)
    return owned


def _label(rc: Dict[str, Any]) -> str:
    meta = rc.get("metadata") or {}
    return f"{meta.get('namespace')}/{meta.get('name')}"


def enforce_caps(api_client: client.ApiClient, user_id: str) -> None:
    """Raise :class:`RayClusterLimitReached` when one more cluster would pass a cap.

    A cap of 0 or less disables that cap. Clusters being deleted do not count.
    """
    live = [rc for rc in list_clusters(api_client) if not (rc.get("metadata") or {}).get("deletionTimestamp")]
    mine = user_hash(user_id)
    own = [rc for rc in live if ((rc.get("metadata") or {}).get("labels") or {}).get(USER_HASH_LABEL) == mine]
    per_user, total = max_per_user(), max_total()
    if per_user > 0 and len(own) >= per_user:
        raise RayClusterLimitReached(
            f"You already have {len(own)} per-job Ray cluster(s) running (limit {per_user}: "
            f"RAY_MAX_CLUSTERS_PER_USER). Wait for one to finish, or ask an operator to raise the limit. "
            f"Running: {', '.join(_label(rc) for rc in own)}."
        )
    if total > 0 and len(live) >= total:
        raise RayClusterLimitReached(
            f"{len(live)} per-job Ray clusters already exist (limit {total}: RAY_MAX_CLUSTERS_TOTAL). "
            "Retry once one finishes. If none of them is running a job, an operator should check "
            f"for clusters that are stuck: {', '.join(_label(rc) for rc in live)}."
        )


def mark_expiry(api_client: client.ApiClient, namespace: str, name: str, after_s: Optional[int] = None) -> None:
    """Stamp ``expires-at`` so teardown survives a restart of the pod that ran the job."""
    expires = str(time.time() + (ttl_s() if after_s is None else after_s))
    client.CustomObjectsApi(api_client).patch_namespaced_custom_object(
        "ray.io", "v1", namespace, "rayclusters", name,
        {"metadata": {"annotations": {EXPIRES_AT_ANNOTATION: expires}}},
    )


def pull_failure(api_client: client.ApiClient, rc: Dict[str, Any], *, now: Optional[datetime] = None,
                 older_than_s: Optional[float] = None) -> Optional[str]:
    """The reason when a pod of this cluster has been unable to pull its image."""
    meta = rc.get("metadata") or {}
    limit = stuck_minutes() * 60 if older_than_s is None else older_than_s
    try:
        pods = client.CoreV1Api(api_client).list_namespaced_pod(
            meta.get("namespace"), label_selector=f"ray.io/cluster={meta.get('name')}").items
    except Exception as exc:  # noqa: BLE001
        logger.warning("[ray-guard] could not list pods of %s: %s", _label(rc), exc)
        return None
    clock = now or _now()
    for pod in pods or []:
        created = _parse(getattr(pod.metadata, "creation_timestamp", None))
        if created is None or (clock - created).total_seconds() < limit:
            continue
        statuses = list(pod.status.container_statuses or []) + list(pod.status.init_container_statuses or [])
        for st in statuses:
            waiting = getattr(getattr(st, "state", None), "waiting", None)
            if waiting is not None and getattr(waiting, "reason", None) in IMAGE_PULL_REASONS:
                return f"pod {pod.metadata.name} in {waiting.reason} for over {stuck_minutes():g} min"
    return None


def reap_reason(api_client: client.ApiClient, rc: Dict[str, Any], *, now: Optional[datetime] = None,
                wall: Optional[float] = None) -> Optional[str]:
    """Why this cluster should be deleted now, or None to keep it."""
    meta = rc.get("metadata") or {}
    if meta.get("deletionTimestamp"):
        return None
    clock = now or _now()
    expires = (meta.get("annotations") or {}).get(EXPIRES_AT_ANNOTATION)
    if expires:
        try:
            if float(expires) <= (wall if wall is not None else time.time()):
                return "expired (job finished and the grace period passed)"
        except ValueError:
            pass
    created = _parse(meta.get("creationTimestamp"))
    if created is not None and max_age_h() > 0 and (clock - created).total_seconds() >= max_age_h() * 3600:
        return f"older than {max_age_h():g} h (RAY_CLUSTER_MAX_AGE_H)"
    return pull_failure(api_client, rc, now=clock)


def reap(api_client: client.ApiClient, *, dry_run: Optional[bool] = None,
         now: Optional[datetime] = None, wall: Optional[float] = None) -> List[Dict[str, str]]:
    """Delete (or, in dry run, only report) clusters that :func:`reap_reason` names.

    Returns one ``{"cluster", "reason", "action"}`` row per cluster acted on. A legacy
    per-job namespace left empty is removed too.
    """
    dry = reaper_dry_run() if dry_run is None else dry_run
    custom = client.CustomObjectsApi(api_client)
    core = client.CoreV1Api(api_client)
    clusters = list_clusters(api_client)
    rows: List[Dict[str, str]] = []
    gone: Dict[str, int] = {}
    for rc in clusters:
        reason = reap_reason(api_client, rc, now=now, wall=wall)
        if not reason:
            continue
        meta = rc["metadata"]
        row = {"cluster": _label(rc), "reason": reason, "action": "would delete" if dry else "deleted"}
        if not dry:
            try:
                custom.delete_namespaced_custom_object(
                    "ray.io", "v1", meta["namespace"], "rayclusters", meta["name"],
                    body=client.V1DeleteOptions(propagation_policy="Background"))
                gone[meta["namespace"]] = gone.get(meta["namespace"], 0) + 1
            except client.ApiException as exc:
                if exc.status != 404:
                    row["action"] = f"delete failed ({exc.status})"
                    logger.warning("[ray-guard] could not delete %s: %s", row["cluster"], exc)
        rows.append(row)
        logger.warning("[ray-guard] %s %s: %s", row["action"], row["cluster"], reason)
    if not dry:
        for ns, n in gone.items():
            remaining = [c for c in clusters if c["metadata"].get("namespace") == ns]
            if LEGACY_NAMESPACE_RE.match(ns) and len(remaining) <= n:
                try:
                    core.delete_namespace(ns)
                except client.ApiException as exc:
                    if exc.status != 404:
                        logger.warning("[ray-guard] could not delete namespace %s: %s", ns, exc)
    return rows


def reap_remote() -> Dict[str, Any]:
    """Celery entry point: connect to the trainer GKE cluster and reap it.

    Only does anything where the legacy provisioner is switched on; the shared-cluster
    deployments never create these clusters, so there is nothing to look after.
    """
    if os.getenv("AVALOKA_ALLOW_LEGACY_RAY_CLUSTER", "").strip().lower() not in {"1", "true", "yes"}:
        return {"enabled": False}
    from app.agents.mta_v2.gcp.get_k8s_api import get_k8s_api
    from app.core import cloud_config

    api_client = get_k8s_api(
        os.getenv("RAY_GKE_CLUSTER_NAME", "ray-gke-trainer"),
        cloud_config.project_id(),
        os.getenv("RAY_GKE_CLUSTER_LOCATION", "us-central1"),
    )
    dry = reaper_dry_run()
    return {"enabled": True, "dry_run": dry, "rows": reap(api_client, dry_run=dry)}
