"""Cost controls for per-job / per-user RayClusters.

Each control is tested against a faked Kubernetes API (no cluster) and each test
fails on the code before this change: MIN_WORKER_REPLICAS was 1, creation waited
forever on a cluster whose pods could not pull, nothing capped or expired a
per-job cluster, the orphan reaper did not recognise a cluster by its namespace,
and a tag missing from the registry was pinned without a look.
"""
from __future__ import annotations

import copy
import shutil
import subprocess
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import pytest
import yaml
from kubernetes import client

from app.agents.mta_v2.gcp import cluster_guard as cg
from app.agents.mta_v2.gcp import create_ray_cluster as crc
from app.agents.mta_v2.inference_service_image.gcp import create_ray_cluster as crc_inf
from app.core import image_check as ic

REPO = Path(__file__).resolve().parents[1]
CHART = REPO / "deploy" / "helm" / "avaloka"
NOW = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)


# ------------------------------------------------------------------ fakes

def _pod(name, reason=None, age_min=60, init=False):
    waiting = SimpleNamespace(reason=reason) if reason else None
    st = SimpleNamespace(state=SimpleNamespace(waiting=waiting), image="img:v0.0.25")
    status = SimpleNamespace(container_statuses=[] if init else [st], init_container_statuses=[st] if init else [])
    return SimpleNamespace(metadata=SimpleNamespace(name=name, creation_timestamp=NOW - timedelta(minutes=age_min)),
                           status=status)


def _rc(name, ns, *, labels=None, annotations=None, age_h=1.0):
    return {"metadata": {"name": name, "namespace": ns, "labels": labels or {}, "annotations": annotations or {},
                         "creationTimestamp": (NOW - timedelta(hours=age_h)).isoformat()}}


class FakeKube:
    """CustomObjectsApi + CoreV1Api in one object, patched over the kubernetes client."""

    def __init__(self, clusters=(), pods=None):
        self.clusters = [copy.deepcopy(c) for c in clusters]
        self.pods = pods or {}          # cluster name -> [pod]
        self.deleted, self.deleted_ns, self.created, self.patched = [], [], [], []
        self.state = None

    # custom objects
    def list_cluster_custom_object(self, group, version, plural):
        return {"items": copy.deepcopy(self.clusters)}

    def create_namespaced_custom_object(self, group, version, namespace, plural, body):
        self.created.append(body)

    def get_namespaced_custom_object(self, group, version, namespace, plural, name):
        return {"status": {"state": self.state} if self.state else {}}

    def delete_namespaced_custom_object(self, group, version, namespace, plural, name, body=None):
        self.deleted.append((namespace, name))
        self.clusters = [c for c in self.clusters
                         if (c["metadata"]["namespace"], c["metadata"]["name"]) != (namespace, name)]

    def patch_namespaced_custom_object(self, group, version, namespace, plural, name, body):
        self.patched.append((namespace, name, body))

    # core
    def list_namespaced_pod(self, namespace, label_selector=""):
        name = label_selector.split("=", 1)[1]
        return SimpleNamespace(items=self.pods.get(name, []))

    def delete_namespace(self, name):
        self.deleted_ns.append(name)


@pytest.fixture
def kube(monkeypatch):
    fake = FakeKube()
    for mod in (cg, crc, crc_inf):
        monkeypatch.setattr(mod.client, "CustomObjectsApi", lambda api_client=None, f=fake: f)
        monkeypatch.setattr(mod.client, "CoreV1Api", lambda api_client=None, f=fake: f)
    for mod in (crc, crc_inf):
        monkeypatch.setattr(mod.time, "sleep", lambda s: None)
    for var in ("RAY_MAX_CLUSTERS_PER_USER", "RAY_MAX_CLUSTERS_TOTAL", "RAY_CLUSTER_MAX_AGE_H",
                "RAY_CLUSTER_STUCK_MINUTES", "RAY_LEGACY_REAPER_DRY_RUN"):
        monkeypatch.delenv(var, raising=False)
    return fake


# ---------------------------------------- (a) minimum workers / autoscaling

@pytest.mark.parametrize("mod", [crc, crc_inf])
def test_min_workers_defaults_to_zero_and_the_autoscaler_can_scale_from_zero(kube, mod):
    kube.state = "ready"
    mod.create_ray_cluster(MagicMock(), "c", worker_replicas=1)
    body = kube.created[0]
    group = body["spec"]["workerGroupSpecs"][0]
    assert mod.MIN_WORKER_REPLICAS == 0
    assert group["minReplicas"] == 0
    assert body["spec"]["enableInTreeAutoscaling"] is True
    assert body["spec"]["autoscalerOptions"]["idleTimeoutSeconds"] == mod.WORKER_IDLE_TIMEOUT_S


@pytest.mark.parametrize("mod", [crc, crc_inf])
def test_initial_replicas_are_clamped_into_the_autoscaler_bounds(kube, mod):
    kube.state = "ready"
    mod.create_ray_cluster(MagicMock(), "c", worker_replicas=99, max_worker_replicas=3)
    group = kube.created[0]["spec"]["workerGroupSpecs"][0]
    assert group["replicas"] == 3 and group["maxReplicas"] == 3


def test_min_workers_is_an_env_setting(monkeypatch):
    monkeypatch.setenv("RAY_TRAINER_MIN_WORKERS", "2")
    import importlib
    try:
        assert importlib.reload(crc).MIN_WORKER_REPLICAS == 2
    finally:
        monkeypatch.delenv("RAY_TRAINER_MIN_WORKERS")
        importlib.reload(crc)


# ------------------------------------ (c) stuck in ImagePullBackOff at creation

@pytest.mark.parametrize("mod", [crc, crc_inf])
def test_creation_deletes_the_cluster_and_fails_when_a_pod_cannot_pull(kube, monkeypatch, mod):
    kube.pods = {"c": [_pod("c-head", "ImagePullBackOff")]}
    monkeypatch.setattr(mod, "PULL_BACKOFF_GRACE_S", 0)
    with pytest.raises(mod.RayClusterNotReady) as exc:
        mod.create_ray_cluster(MagicMock(), "c")
    assert "ImagePullBackOff" in str(exc.value) and "deleted" in str(exc.value)
    assert kube.deleted == [("default", "c")]


@pytest.mark.parametrize("mod", [crc, crc_inf])
def test_creation_does_not_wait_forever_for_a_cluster_that_is_just_slow(kube, monkeypatch, mod):
    clock = iter(range(0, 100000, 400))
    monkeypatch.setattr(mod.time, "monotonic", lambda: next(clock))
    with pytest.raises(mod.RayClusterNotReady, match="did not become Ready within 900 s"):
        mod.create_ray_cluster(MagicMock(), "c")
    assert kube.deleted == [("default", "c")]


# ------------------------------------------------------------ (b) caps

def _owned(n, user, ns_prefix="ray-trainer-"):
    return [_rc("ray-gke-trainer", f"{ns_prefix}{i}{user[:3]}", labels={cg.MANAGED_BY_LABEL: cg.MANAGED_BY_VALUE,
                                                                       cg.USER_HASH_LABEL: cg.user_hash(user)})
            for i in range(n)]


def test_per_user_cap_refuses_the_third_cluster_with_a_clear_error(kube):
    kube.clusters = _owned(2, "alice")
    with pytest.raises(cg.RayClusterLimitReached, match="RAY_MAX_CLUSTERS_PER_USER") as exc:
        cg.enforce_caps(MagicMock(), "alice")
    assert "limit 2" in str(exc.value) and "ray-trainer-0ali" in str(exc.value)
    cg.enforce_caps(MagicMock(), "bob")   # someone else is not affected


def test_total_cap_counts_every_users_clusters_and_unlabelled_legacy_ones(kube):
    kube.clusters = _owned(2, "a") + _owned(2, "b") + _owned(1, "c") + [_rc("ray-gke-trainer", "ray-trainer-5bd923f0")]
    with pytest.raises(cg.RayClusterLimitReached, match="RAY_MAX_CLUSTERS_TOTAL"):
        cg.enforce_caps(MagicMock(), "newcomer")


def test_caps_are_configurable_and_zero_disables(kube, monkeypatch):
    kube.clusters = _owned(2, "alice")
    monkeypatch.setenv("RAY_MAX_CLUSTERS_PER_USER", "3")
    cg.enforce_caps(MagicMock(), "alice")
    monkeypatch.setenv("RAY_MAX_CLUSTERS_PER_USER", "0")
    monkeypatch.setenv("RAY_MAX_CLUSTERS_TOTAL", "0")
    cg.enforce_caps(MagicMock(), "alice")


def test_clusters_being_deleted_do_not_count(kube):
    kube.clusters = _owned(2, "alice")
    for c in kube.clusters:
        c["metadata"]["deletionTimestamp"] = NOW.isoformat()
    cg.enforce_caps(MagicMock(), "alice")


def test_other_namespaces_clusters_are_not_counted(kube):
    kube.clusters = [_rc("avaloka-raycluster", "default"), _rc("ray-u-abc", "ray-users")]
    kube.clusters += _owned(5, "x")
    cg.enforce_caps(MagicMock(), "alice")   # shared + per-user clusters are not this path


def _train(rt, **patches):
    plan = {"model_type": "classification", "model_name": "m", "model_description": "", "model_version": "1",
            "hyperparameter_config": {}, "ray_config": {"num_workers": 1, "cpu_per_worker": 1, "memory_per_worker": "1Gi"},
            "data_config": {"dataset_uri": "s3://b/x.csv", "feature_columns": ["a"], "target_column": "t"}}
    return rt.RayTrainer(user_id="alice", session_id="s").train(plan)


@pytest.fixture
def legacy_on(monkeypatch):
    monkeypatch.delenv("MTA_RAY_DASHBOARD_URL", raising=False)
    monkeypatch.setenv("AVALOKA_ALLOW_LEGACY_RAY_CLUSTER", "1")
    monkeypatch.setenv("MTA_RAY_SUBMISSION_MODE", "direct")


def test_the_trainer_stops_at_the_cap_before_creating_anything(kube, legacy_on):
    from app.agents.mta_v2 import ray_trainer as rt
    kube.clusters = _owned(2, "alice")
    with patch.object(rt, "create_ray_cluster") as create, patch.object(rt, "create_namespace") as ns, \
         patch.object(rt, "get_k8s_api", return_value=MagicMock()), \
         patch.object(rt.RayTrainer, "_read_gcp_sa_json", return_value="{}", create=True):
        result = _train(rt)
    assert result["status"] == "error" and "RAY_MAX_CLUSTERS_PER_USER" in result["error"]
    create.assert_not_called()
    ns.assert_not_called()


def test_the_trainer_stamps_every_cluster_so_the_reaper_can_find_it(kube, legacy_on):
    from app.agents.mta_v2 import ray_trainer as rt
    seen = {}
    with patch.object(rt, "create_ray_cluster", side_effect=lambda *a, **k: seen.update(k) or (_ for _ in ()).throw(RuntimeError("stop"))), \
         patch.object(rt, "create_namespace"), patch.object(rt, "get_k8s_api", return_value=MagicMock()), \
         patch.object(rt.RayTrainer, "_read_gcp_sa_json", return_value="{}", create=True), \
         patch.object(rt.RayTrainer, "_schedule_cluster_deletion"):
        _train(rt)
    assert seen["labels"][cg.MANAGED_BY_LABEL] == cg.MANAGED_BY_VALUE
    assert seen["labels"][cg.USER_HASH_LABEL] == cg.user_hash("alice")
    assert "alice" not in str(seen["labels"]) + str(seen["annotations"])


# --------------------------------------------- (c) the reaper: TTL, age, stuck

def test_reaper_collects_the_dead_cluster_that_cost_926_dollars(kube):
    """Name and namespace as found live: no labels, 91 days old, pods in ImagePullBackOff."""
    kube.clusters = [_rc("ray-gke-trainer", "ray-trainer-5bd923f0", age_h=91 * 24)]
    kube.pods = {"ray-gke-trainer": [_pod("head", "ImagePullBackOff", age_min=33 * 24 * 60)]}
    rows = cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp())
    assert [r["cluster"] for r in rows] == ["ray-trainer-5bd923f0/ray-gke-trainer"]
    assert kube.deleted == [("ray-trainer-5bd923f0", "ray-gke-trainer")]
    assert kube.deleted_ns == ["ray-trainer-5bd923f0"], "the empty per-job namespace goes too"


def test_reaper_stuck_rule_acts_before_the_age_limit(kube):
    kube.clusters = [_rc("ray-gke-trainer", "ray-trainer-aa", age_h=1)]
    kube.pods = {"ray-gke-trainer": [_pod("w", "ErrImagePull", age_min=25)]}
    rows = cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp())
    assert rows and "ErrImagePull" in rows[0]["reason"]


def test_reaper_keeps_a_young_pod_still_pulling_and_a_healthy_cluster(kube):
    kube.clusters = [_rc("a", "ray-trainer-1", age_h=1), _rc("b", "ray-trainer-2", age_h=1)]
    kube.pods = {"a": [_pod("p", "ImagePullBackOff", age_min=5)], "b": [_pod("p", None)]}
    assert cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp()) == []
    assert kube.deleted == []


def test_reaper_deletes_an_expired_cluster_and_keeps_an_unexpired_one(kube):
    labels = {cg.MANAGED_BY_LABEL: cg.MANAGED_BY_VALUE}
    kube.clusters = [
        _rc("done", "ray-trainer-1", labels=labels, annotations={cg.EXPIRES_AT_ANNOTATION: str(NOW.timestamp() - 5)}),
        _rc("fresh", "ray-trainer-2", labels=labels, annotations={cg.EXPIRES_AT_ANNOTATION: str(NOW.timestamp() + 600)}),
    ]
    rows = cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp())
    assert [r["cluster"] for r in rows] == ["ray-trainer-1/done"]


def test_reaper_max_age_is_configurable(kube, monkeypatch):
    kube.clusters = [_rc("old", "ray-trainer-1", age_h=5)]
    assert cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp()) == []
    monkeypatch.setenv("RAY_CLUSTER_MAX_AGE_H", "4")
    assert len(cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp())) == 1


def test_reaper_is_report_only_by_default(kube):
    kube.clusters = [_rc("ray-gke-trainer", "ray-trainer-5bd923f0", age_h=91 * 24)]
    rows = cg.reap(MagicMock(), now=NOW, wall=NOW.timestamp())
    assert rows[0]["action"] == "would delete"
    assert kube.deleted == [] and kube.deleted_ns == []


def test_reaper_never_touches_shared_or_per_user_clusters(kube):
    kube.clusters = [_rc("avaloka-raycluster", "default", age_h=900), _rc("ray-u-1", "ray-users", age_h=900)]
    assert cg.reap(MagicMock(), dry_run=False, now=NOW, wall=NOW.timestamp()) == []


def test_celery_entry_point_is_inert_unless_the_legacy_path_is_on(monkeypatch):
    monkeypatch.delenv("AVALOKA_ALLOW_LEGACY_RAY_CLUSTER", raising=False)
    assert cg.reap_remote() == {"enabled": False}


def test_a_finished_job_stamps_an_expiry_that_outlives_the_process(kube):
    cg.mark_expiry(MagicMock(), "ray-trainer-1", "ray-gke-trainer", after_s=100)
    ns, name, body = kube.patched[0]
    assert (ns, name) == ("ray-trainer-1", "ray-gke-trainer")
    assert float(body["metadata"]["annotations"][cg.EXPIRES_AT_ANNOTATION]) > 0


# ----------------------------------------- the orphan reaper in the shared path

def test_orphan_reaper_recognises_a_cluster_by_its_namespace():
    from app.infra import ray_reaper
    assert ray_reaper.looks_orphan({"name": "ray-gke-trainer", "namespace": "ray-trainer-5bd923f0", "labels": {}})
    assert not ray_reaper.looks_orphan({"name": "avaloka-raycluster", "namespace": "default", "labels": {}})
    assert not ray_reaper.looks_orphan({"name": "x", "namespace": "ray-training", "labels": {}})


def test_orphan_reaper_survives_the_namespaced_role_refusing_a_cluster_wide_list(monkeypatch):
    from app.infra import ray_reaper

    class Denied(Exception):
        status = 403

    k = ray_reaper.K8s.__new__(ray_reaper.K8s)
    custom = MagicMock()
    custom.list_cluster_custom_object.side_effect = Denied()
    custom.list_namespaced_custom_object.return_value = {"items": [{"metadata": {"name": "x"}}]}
    k.custom = custom
    assert k.list_ray("rayclusters") == [{"metadata": {"name": "x"}}]
    custom.list_namespaced_custom_object.assert_called_once()
    core = MagicMock()
    core.list_namespace.side_effect = Denied()
    k.core = core
    assert k.list_namespaces() == []


# ------------------------------------------------------ (d) the image exists

class Registry:
    def __init__(self, responses):
        self.responses, self.calls = list(responses), []

    def __call__(self, method, url, headers):
        self.calls.append((method, url, dict(headers)))
        return self.responses.pop(0)


@pytest.fixture
def preflight(monkeypatch):
    monkeypatch.setenv("RAY_IMAGE_PREFLIGHT", "1")
    ic._cache.clear()


def test_a_missing_tag_fails_fast_with_a_plain_message(preflight):
    reg = Registry([(404, {})])
    with pytest.raises(ic.ImageNotFound) as exc:
        ic.require("us-central1-docker.pkg.dev/p/r/train-docker-image:v0.0.25", fetch=reg)
    msg = str(exc.value)
    assert "v0.0.25" in msg and "does not exist" in msg and "ImagePullBackOff" in msg
    assert reg.calls[0][0] == "HEAD" and reg.calls[0][1].endswith("/v2/p/r/train-docker-image/manifests/v0.0.25")


def test_an_existing_tag_passes_and_is_cached(preflight):
    reg = Registry([(200, {})])
    assert ic.require("ghcr.io/o/avaloka-ray:1.0", fetch=reg) == ic.EXISTS
    assert ic.require("ghcr.io/o/avaloka-ray:1.0", fetch=reg) == ic.EXISTS
    assert len(reg.calls) == 1


def test_a_bearer_challenge_is_answered_anonymously(preflight):
    reg = Registry([(401, {"Www-Authenticate": 'Bearer realm="https://auth.example/token",service="r",scope="repository:o/i:pull"'}),
                    (200, {})])
    seen = []
    assert ic.check("registry.example.com/o/i:1", fetch=reg,
                    fetch_json=lambda url: seen.append(url) or {"token": "t"}) == ic.EXISTS
    assert reg.calls[1][2]["Authorization"] == "Bearer t"
    assert "scope=repository:o/i:pull" in seen[0]


@pytest.mark.parametrize("responses", [[(403, {})], [(500, {})], [(401, {})]])
def test_an_answer_we_cannot_judge_never_blocks_creation(preflight, responses):
    assert ic.require("registry.example.com/o/i:1", fetch=Registry(responses)) == ic.UNKNOWN


def test_a_network_error_never_blocks_creation(preflight):
    def boom(*a):
        raise OSError("no route")
    assert ic.require("registry.example.com/o/i:1", fetch=boom) == ic.UNKNOWN


def test_local_names_and_the_off_switch_are_skipped(preflight, monkeypatch):
    boom = Registry([])
    assert ic.check("avaloka-ray:latest", fetch=boom) == ic.SKIPPED
    assert ic.check("localhost:5001/x:1", fetch=boom) == ic.SKIPPED
    monkeypatch.setenv("RAY_IMAGE_PREFLIGHT", "0")
    assert ic.check("registry.example.com/o/i:1", fetch=boom) == ic.SKIPPED
    assert boom.calls == []


def test_docker_hub_references_resolve():
    assert ic.parse("rayproject/ray:2.56.0-py311") == ("registry-1.docker.io", "rayproject/ray", "2.56.0-py311")
    assert ic.parse("ubuntu") is None
    assert ic.parse("gcr.io/p/i@sha256:ab") == ("gcr.io", "p/i", "sha256:ab")


def test_the_trainer_does_not_create_a_cluster_for_a_missing_image(kube, legacy_on, monkeypatch):
    from app.agents.mta_v2 import ray_trainer as rt
    monkeypatch.setenv("RAY_TRAINING_DOCKER_URI", "us-central1-docker.pkg.dev/p/r/train-docker-image:v0.0.25")
    with patch.object(ic, "check", return_value=ic.MISSING), \
         patch.object(rt, "create_ray_cluster") as create, patch.object(rt, "create_namespace") as ns, \
         patch.object(rt, "get_k8s_api", return_value=MagicMock()) as gke, \
         patch.object(rt.RayTrainer, "_read_gcp_sa_json", return_value="{}", create=True):
        result = _train(rt)
    assert result["status"] == "error" and "v0.0.25" in result["error"] and "RAY_TRAINING_DOCKER_URI" in result["error"]
    create.assert_not_called()
    ns.assert_not_called()
    gke.assert_not_called()


# ------------------------------------------------------ per-user clusters

@pytest.fixture
def urc_api(monkeypatch):
    from app.infra import user_ray_clusters as urc
    from tests.test_user_ray_clusters import FakeApi, FakeNetApi
    api = FakeApi()
    monkeypatch.setattr(urc, "_API", api)
    monkeypatch.setattr(urc, "_NET_API", FakeNetApi())
    monkeypatch.setenv("RAY_PER_USER_CLUSTERS", "1")
    monkeypatch.setenv("RAY_PER_USER_CLUSTER_PLANS", "*")
    return api


def test_per_user_clusters_have_a_total_cap_and_an_existing_one_can_still_restart(urc_api, monkeypatch):
    from app.infra import user_ray_clusters as urc
    monkeypatch.setenv("RAY_USER_CLUSTER_MAX_TOTAL", "2")
    urc.start("u1")
    urc.start("u2")
    with pytest.raises(urc.UserClusterLimitReached, match="RAY_USER_CLUSTER_MAX_TOTAL"):
        urc.start("u3")
    assert len(urc_api.objs) == 2
    urc.start("u1")   # already exists: touched, not refused


def test_per_user_cap_zero_disables(urc_api, monkeypatch):
    from app.infra import user_ray_clusters as urc
    monkeypatch.setenv("RAY_USER_CLUSTER_MAX_TOTAL", "0")
    for u in ("a", "b", "c"):
        urc.start(u)
    assert len(urc_api.objs) == 3


def test_per_user_start_refuses_a_missing_image_before_creating(urc_api, monkeypatch):
    from app.infra import user_ray_clusters as urc
    monkeypatch.setattr(ic, "check", lambda image, **k: ic.MISSING)
    monkeypatch.setenv("RAY_USER_CLUSTER_IMAGE", "registry.example.com/o/ray:gone")
    with pytest.raises(ic.ImageNotFound, match="RAY_USER_CLUSTER_IMAGE"):
        urc.start("u1")
    assert urc_api.objs == {}


def test_per_user_reaper_deletes_an_unready_unused_cluster_after_30_minutes_not_60(urc_api, monkeypatch):
    from app.infra import user_ray_clusters as urc
    urc.start("u1")
    name = urc.cluster_name("u1")
    created = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    urc_api.objs[name]["metadata"]["creationTimestamp"] = urc._iso(created)
    urc_api.last_active(name, created)
    monkeypatch.setattr(urc, "_active_jobs", lambda url: pytest.fail("never asked: it never became ready"))
    assert urc.reap_idle(now=created + timedelta(minutes=29))["deleted"] == []
    out = urc.reap_idle(now=created + timedelta(minutes=31))
    assert out["deleted"] == [name] and out["stuck"] == [name]


def test_per_user_reaper_keeps_an_unready_cluster_someone_is_using(urc_api, monkeypatch):
    from app.infra import user_ray_clusters as urc
    urc.start("u1")
    name = urc.cluster_name("u1")
    created = datetime(2026, 12, 3, 12, 0, tzinfo=timezone.utc)
    urc_api.objs[name]["metadata"]["creationTimestamp"] = urc._iso(created)
    urc_api.last_active(name, created + timedelta(minutes=30))   # a heartbeat
    assert urc.reap_idle(now=created + timedelta(minutes=45))["deleted"] == []


# ------------------------------------------------- (e) chart: knobs, reaper, RBAC

def _render(*args):
    helm = shutil.which("helm")
    if helm is None:
        pytest.skip("helm is not installed")
    run = subprocess.run([helm, "template", "t", str(CHART), *args], capture_output=True, text=True)
    assert run.returncode == 0, run.stderr[-1500:]
    return [d for d in yaml.safe_load_all(run.stdout) if d]


def _config(docs):
    return next(d["data"] for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"].endswith("-config"))


def test_chart_defaults_are_safe_and_the_reaper_starts_report_only():
    data = _config(_render())
    assert data["RAY_LEGACY_REAPER_DRY_RUN"] == "1"
    assert data["RAY_TRAINER_MIN_WORKERS"] == "0"
    assert data["RAY_MAX_CLUSTERS_PER_USER"] == "2" and data["RAY_MAX_CLUSTERS_TOTAL"] == "6"
    assert data["RAY_CLUSTER_MAX_AGE_H"] == "24" and data["RAY_CLUSTER_STUCK_MINUTES"] == "20"
    assert data["RAY_IMAGE_PREFLIGHT"] == "1"
    assert data["RAY_USER_CLUSTER_MAX_TOTAL"] == "20"


def test_chart_knobs_are_overridable():
    data = _config(_render("--set", "rayCost.legacyReaperDryRun=false", "--set", "rayCost.maxClustersTotal=3",
                           "--set", "rayCost.imagePreflight=false"))
    assert data["RAY_LEGACY_REAPER_DRY_RUN"] == "0" and data["RAY_MAX_CLUSTERS_TOTAL"] == "3"
    assert data["RAY_IMAGE_PREFLIGHT"] == "0"


def test_the_workers_role_can_delete_rayclusters_and_there_is_no_cluster_wide_role():
    docs = _render()
    assert not [d for d in docs if d.get("kind") in {"ClusterRole", "ClusterRoleBinding"}]
    roles = [d for d in docs if d.get("kind") == "Role" and d["metadata"]["name"].endswith("celery")]
    assert roles, "the Celery worker Role is not rendered"
    grants = [r for role in roles for r in role["rules"]
              if "rayclusters" in r.get("resources", []) and "ray.io" in r.get("apiGroups", [])]
    assert grants and all("delete" in g["verbs"] and "list" in g["verbs"] for g in grants)


def test_the_reaper_is_scheduled_and_registered_with_celery_beat():
    from app.core import celery_app as ca
    entry = ca.celery_app.conf.beat_schedule["reap-legacy-trainer-clusters"]
    assert entry["task"] == "app.core.celery_app.reap_legacy_trainer_clusters"
    assert entry["task"] in ca.celery_app.tasks
    assert ca.celery_app.conf.beat_schedule["reap-orphan-ray"]
