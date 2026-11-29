"""C2 — clusterless chart invariants (plan suites E1, E2.07, E6.08/E6.09, E7.09, E11.10/E11.12, E14.06/E14.10).

Everything here is a pure filesystem/YAML assertion over ``deploy/``: no cluster,
no kubectl, no helm binary. Helm templates are scanned line-wise / by regex
(``yaml.safe_load`` chokes on ``{{ }}``); the values files and ``Chart.yaml``
carry no templating and are parsed with ``yaml.safe_load``. Templates are located
by scanning the whole chart tree for their component label rather than by
filename, so a moved template cannot silently pass.

Runs identically in every mode — nothing here is deployed-only. The single
mode-dependent leg is E1.05 (webui/local-Supabase templates), which lives only on
branch ``ui-k8s-deploy-1.5.2`` and skips when those templates are absent.
"""
from __future__ import annotations

import os
import pathlib
import re
from typing import Iterator, Optional

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
DEPLOY_ROOT = REPO_ROOT / "deploy"
CHART_ROOT = DEPLOY_ROOT / "helm" / "avaloka"
CHART_VALUES = CHART_ROOT / "values.yaml"
OVERLAY_DIR = CHART_ROOT / "values"
RAY_MANIFEST_DIR = DEPLOY_ROOT / "helm" / "ray"
DEPLOY_README = DEPLOY_ROOT / "README.md"
LEGACY_CHART_DIRS = (DEPLOY_ROOT / "avaloka", DEPLOY_ROOT / "avaloka-router")

# Overlays intended for a real cluster; minikube is the dev/local overlay.
NON_DEV_OVERLAYS = ("values-gke.yaml", "values-eks.yaml", "values-aks.yaml", "values-onprem.yaml")

MUTABLE_TAGS = frozenset({"latest", "main", "master", "dev", "develop", "stable", "edge", ""})

# Workloads the chart ships everywhere, and the additions the UI merge brings in.
# Split so the pin holds on both branches without losing its E6.08 evidence value.
BASE_CHART_COMPONENTS = frozenset({"api", "langgraph", "redis", "chroma", "postgres", "ui"})
UI_MERGE_CHART_COMPONENTS = frozenset(
    {"webui", "supabase-db", "supabase-auth", "supabase-rest", "supabase-kong"}
)
# `gateway` labels the cloud load-balancer objects (Gateway, HTTPRoute and the
# provider policy CRDs), not a pod. It runs nothing in-cluster, so it is pinned
# apart from the workload sets above — the executor check below still applies.
INGRESS_CHART_COMPONENTS = frozenset({"gateway"})
# Components that shipped without ever being added to a pin: `mcp` (multi-tenant
# MCP server) and `supabase-functions` (edge runtime). Recorded here so the
# inventory check is meaningful again rather than permanently red.
UNPINNED_LEGACY_COMPONENTS = frozenset({"mcp", "supabase-functions"})
# Shared model/data plane: local installs run an in-cluster S3 (SeaweedFS; the
# MinIO it replaced is retained values-gated for one release as the rollback
# path) while cloud overlays use managed object storage; MLflow provides the
# tracking and model-registry API. Both stores are listed because both templates
# are in the tree -- see test_c6_01 for which one is on by default.
#
# `seaweedfs-bucket` and `chroma-seed` are hook Jobs, not long-running workloads.
# They carry their own component labels so the object store's NetworkPolicy can
# name them as S3 clients (and so the bucket hook is not a backend of the store's
# Service, which it was while it shared the store's label).
STORAGE_CHART_COMPONENTS = frozenset(
    {"seaweedfs", "seaweedfs-bucket", "chroma-seed", "minio", "mlflow"}
)
# Model serving (2026-11): one model-server Deployment serves every trained model
# from the MLflow registry, zero replicas when idle; the GPU twin is values-gated
# and also idles at zero. Both are workloads of the chart by design.
SERVING_CHART_COMPONENTS = frozenset({"model-server", "model-server-gpu"})
# Background execution. E6.08 was the defect that none of this shipped; celery.yaml
# now runs a worker and a beat/RedBeat scheduler, so these are expected workloads.
EXECUTOR_CHART_COMPONENTS = frozenset({"celery", "celery-executor", "celery-redbeat"})
# Where model-written code runs (templates/executor.yaml): no egress, no
# secrets, no ServiceAccount token. Not a task executor in the E6.08 sense --
# it runs a script the API hands it, it does not consume a queue.
SANDBOX_CHART_COMPONENTS = frozenset({"code-executor"})
# Opt-in tiers, all disabled by default: the layer-4 vector store and its etcd,
# the local inference server, the remaining Supabase pieces, and the /execute
# service for the k8s execution path (executeService.enabled).
# The one-shot Celery result backfill Job (ops.backfillCeleryResults) is opt-in too.
OPTIONAL_CHART_COMPONENTS = frozenset(
    {"milvus", "etcd", "local-llm", "supabase-storage", "supabase-email-templates", "execute-service",
     "ops-backfill-celery-results"}
)
# Labels on objects that run nothing: the NetworkPolicy around the KubeRay pods
# (`ray`) and the Secret holding their auth token (`ray-auth`). The Ray pods
# themselves come from deploy/helm/ray, applied after the chart.
RAY_AUTH_CHART_COMPONENTS = frozenset({"ray", "ray-auth"})

_CELERY_WORKER_RE = re.compile(r"celery[^\n]{0,120}\b(worker|beat)\b", re.IGNORECASE)
_NETWORK_POLICY_RE = re.compile(r"^\s*kind:\s*NetworkPolicy\s*$", re.MULTILINE)
_AUTOMOUNT_OFF_RE = re.compile(r"^\s*automountServiceAccountToken:\s*false\s*$", re.MULTILINE)
_SHARED_SA_RE = re.compile(r'serviceAccountName:\s*\{\{\s*include\s+"avaloka\.serviceAccountName"')
_DEPRECATION_RE = re.compile(r"deprecat|legacy|do not use|no longer maintained", re.IGNORECASE)


def _read(path: pathlib.Path) -> str:
    return path.read_text(encoding="utf-8", errors="ignore")


def _files_under(root: pathlib.Path) -> Iterator[pathlib.Path]:
    for path in sorted(root.rglob("*")):
        if path.is_file():
            yield path


def _chart_files() -> list[pathlib.Path]:
    return list(_files_under(CHART_ROOT))


def _deploy_files() -> list[pathlib.Path]:
    return list(_files_under(DEPLOY_ROOT))


def _grep_deploy(pattern: str) -> list[str]:
    """Repo-relative paths of every file under deploy/ containing `pattern` (case-insensitive)."""
    rx = re.compile(pattern, re.IGNORECASE)
    return [
        str(path.relative_to(REPO_ROOT)).replace("\\", "/")
        for path in _deploy_files()
        if rx.search(_read(path))
    ]


def _template_for_component(component: str) -> Optional[pathlib.Path]:
    """Chart file carrying `app.kubernetes.io/component: <component>` on a workload."""
    # Whole-value match. A substring needle resolved `chroma` to whichever file
    # sorted first among chroma.yaml and chroma-seed.yaml once the seed Job gained
    # its own `chroma-seed` label, and pointed the durability tests at a Job.
    rx = re.compile(
        rf"^\s*app\.kubernetes\.io/component:\s*{re.escape(component)}\s*$", re.MULTILINE
    )
    for path in _chart_files():
        if rx.search(_read(path)):
            return path
    return None


def _chart_components() -> set[str]:
    rx = re.compile(r"^\s*app\.kubernetes\.io/component:\s*(\S+)\s*$", re.MULTILINE)
    found: set[str] = set()
    for path in _chart_files():
        found.update(rx.findall(_read(path)))
    return found


def _load_values(path: pathlib.Path) -> dict:
    data = yaml.safe_load(_read(path))
    return data if isinstance(data, dict) else {}


def _is_immutable_image(repository: str, tag: str) -> bool:
    if "@sha256:" in repository or "@sha256:" in tag:
        return True
    return tag.strip().lower() not in MUTABLE_TAGS


# --------------------------------------------------------------------------- E1
def test_e1_01_real_chart_is_present_and_identified() -> None:
    """deploy/helm/avaloka is the real chart: Chart.yaml (plain YAML) names it `avaloka` and templates exist."""
    assert CHART_ROOT.is_dir(), f"real chart missing at {CHART_ROOT}"
    chart = _load_values(CHART_ROOT / "Chart.yaml")
    assert chart.get("name") == "avaloka", f"unexpected chart name: {chart.get('name')!r}"
    assert chart.get("apiVersion") == "v2"
    templates = sorted(p.name for p in (CHART_ROOT / "templates").glob("*.yaml"))
    for required in ("configmap.yaml", "deployment.yaml", "secret.yaml", "service.yaml"):
        assert required in templates, f"{required} missing from the chart; got {templates}"


def test_e1_02_pins_chart_workload_inventory() -> None:
    """Pins the exact set of component labels the chart ships (line-scan of every chart file).

    Pins the workload set behind E6.08: the chart runs API + langgraph + redis +
    chroma + postgres + ui, plus the webui/Supabase stack once the UI merge is in
    the tree - and no task-executing component in either case. Adding a component
    must update this pin.
    """
    components = _chart_components()
    assert BASE_CHART_COMPONENTS <= components, (
        f"chart lost a core workload: missing {sorted(BASE_CHART_COMPONENTS - components)}"
    )
    unexpected = (
        components
        - BASE_CHART_COMPONENTS
        - UI_MERGE_CHART_COMPONENTS
        - INGRESS_CHART_COMPONENTS
        - UNPINNED_LEGACY_COMPONENTS
        - STORAGE_CHART_COMPONENTS
        - EXECUTOR_CHART_COMPONENTS
        - SANDBOX_CHART_COMPONENTS
        - OPTIONAL_CHART_COMPONENTS
        - SERVING_CHART_COMPONENTS
        - RAY_AUTH_CHART_COMPONENTS
    )
    assert not unexpected, (
        f"chart gained unpinned workload(s) {sorted(unexpected)}; decide whether they belong "
        f"and update the *_CHART_COMPONENTS pins at the top of this module"
    )
    # The inverse of the original assertion. This pin used to require that NO
    # task-executing workload shipped, which was the evidence for DEFECT E6.08.
    # The defect is fixed, so the same inventory now has to show the executor
    # still present -- losing it again would silently restore the bug.
    executors = {c for c in components if re.search(r"celery|worker|beat|scheduler", c)}
    assert executors, (
        "the chart no longer ships a task-executing workload; DEFECT E6.08 would "
        "be back: .delay() enqueues are swallowed and RedBeat entries never fire"
    )


@pytest.mark.parametrize(
    "overlay", ["values-gke.yaml", "values-eks.yaml", "values-aks.yaml", "values-minikube.yaml", "values-onprem.yaml"]
)
def test_e1_03_values_overlay_parses_and_sets_image(overlay: str) -> None:
    """Every shipped overlay is loadable YAML and re-points image.repository for its target."""
    path = OVERLAY_DIR / overlay
    if not path.is_file():
        pytest.skip(f"overlay {overlay} not present at {path}")
    values = _load_values(path)
    image = values.get("image") or {}
    assert image.get("repository"), f"{overlay} does not set image.repository"


@pytest.mark.parametrize("component", ["webui", "supabase"])
def test_e1_05_branch_only_templates_are_values_gated(component: str) -> None:
    """The webui / local-Supabase templates, when present, are opt-in behind a .Values toggle."""
    matches = [p for p in _chart_files() if component in p.name.lower()]
    if not matches:
        pytest.skip(
            f"chart template for {component!r} is absent on this branch - it exists only on "
            "branch ui-k8s-deploy-1.5.2 (covered by the UI-wiring suite there)"
        )
    for path in matches:
        lines = _read(path).splitlines()
        gate = next((i for i, line in enumerate(lines)
                     if line.lstrip().startswith("{{- if .Values")), None)
        assert gate is not None, (
            f"{path.name} has no `{{{{- if .Values...}}}}` gate, so disabling the "
            "component still deploys it"
        )

        # Anything emitted BEFORE the gate ships unconditionally. A
        # PersistentVolumeClaim there is deliberate -- both minio.yaml and
        # supabase.yaml keep their PVCs outside the gate so that turning the
        # component off does not delete its data. A workload is not: that would
        # run whether or not the component is enabled.
        #
        # This used to assert the gate was on line 1, which failed the moment a
        # template opened with a `$fullname :=` assignment -- a formatting
        # detail, not a gating one.
        workloads = {"Deployment", "StatefulSet", "DaemonSet", "Job", "CronJob", "Pod"}
        ungated = [
            line.split(":", 1)[1].strip()
            for line in lines[:gate]
            if line.startswith("kind:") and line.split(":", 1)[1].strip() in workloads
        ]
        assert not ungated, (
            f"{path.name} emits {ungated} before its `{{{{- if .Values...}}}}` gate, so "
            "they deploy even when the component is disabled"
        )


# --------------------------------------------------------------------------- E2.07
def test_e2_07_no_insecure_auth_escape_hatch_under_deploy() -> None:
    """AVALOKA_ALLOW_INSECURE_AUTH appears in no values file, template or overlay under deploy/ (recursive text scan)."""
    offenders = _grep_deploy(r"AVALOKA_ALLOW_INSECURE_AUTH")
    assert offenders == [], f"auth bypass flag reachable from a deploy artifact: {offenders}"


# --------------------------------------------------------------------------- E6.08
def test_e6_08_chart_runs_a_celery_worker() -> None:
    """Some chart template must launch a celery worker/beat process.

    Was DEFECT E6.08 (P0), xfail(strict): the chart shipped no task-executing
    component at all, so .delay() enqueues were swallowed and RedBeat entries
    never fired. celery.yaml now runs both a worker and a beat/RedBeat
    scheduler, so the xfail is gone and this is an ordinary assertion.
    """
    runners = [
        str(p.relative_to(CHART_ROOT)).replace("\\", "/")
        for p in _chart_files()
        if _CELERY_WORKER_RE.search(_read(p))
    ]
    assert runners, "no chart template starts a celery worker or beat scheduler"


def test_e6_08_celery_broker_is_configured() -> None:
    """A worker without a broker is the same silence as a broker without a worker.

    The inverse of this test used to assert CELERY_REDIS_URL was set *nowhere*,
    pinning the state where neither existed. Now that celery.yaml runs a worker,
    the broker has to be wired or the pair disagrees.

    It must also be derived from the release rather than hardcoded:
    app/core/celery_app.py falls back to redis://avaloka-redis:6379/0, which is
    the wrong host whenever nameOverride is set -- the worker would point at a
    service that does not exist, and nothing would say so.
    """
    configured = {
        str(p.relative_to(CHART_ROOT)).replace("\\", "/")
        for p in _chart_files()
        if "CELERY_REDIS_URL" in _read(p)
    }
    assert configured, (
        "celery.yaml runs a worker but no chart file sets CELERY_REDIS_URL; "
        "the worker would fall back to a hardcoded host"
    )
    for rel in configured:
        text = _read(CHART_ROOT / rel)
        for line in text.splitlines():
            if "CELERY_REDIS_URL" in line and not line.strip().startswith("#"):
                assert "include" in line or "{{" in line, (
                    f"{rel} hardcodes CELERY_REDIS_URL ({line.strip()}); derive it "
                    f"from the release so nameOverride installs still reach Redis"
                )


# --------------------------------------------------------------------------- E6.09
#: Stores whose data must outlive the pod that wrote it. Each is a StatefulSet
#: with a volumeClaimTemplate, so the claim is owned by the workload rather than
#: standing beside it and is not orphaned when the workload is removed.
#:
#: This comment used to say the volume "follows the pod when it is rescheduled
#: instead of being left on a node that went away". That is not what a
#: volumeClaimTemplate does, and on the StorageClass these clusters actually run
#: it is false: a local-path PV is a node-local hostPath pinned by nodeAffinity,
#: so a pod that cannot be placed back on the original node stays Pending
#: forever. Surviving node loss needs a replicating StorageClass -- values.yaml's
#: storage.className commentary states this correctly.
DURABLE_STATEFULSETS = {"redis", "chroma", "postgres"}

#: Stores that keep a standalone PVC rather than a volumeClaimTemplate. These
#: hold data a user would notice losing -- uploaded datasets, trained models,
#: the DTA connection registry -- and moving them to a volumeClaimTemplate
#: would orphan the existing claim on upgrade. The claim is durable either way.
DURABLE_STANDALONE_PVCS = {
    "templates/mcp.yaml", "templates/seaweedfs.yaml", "templates/minio.yaml",
}


@pytest.mark.parametrize("component", sorted(DURABLE_STATEFULSETS))
def test_e6_09_stateful_stores_own_a_volume_claim_template(component: str) -> None:
    """redis/chroma/postgres are StatefulSets that claim their own storage.

    This reverses the Day-0 decision that in-cluster state is ephemeral, and the
    reversal is the point. memory_plane describes Redis as durable -- "survives
    redeploys" -- while redis.yaml mounted nothing at all, and postgres held the
    layer-3 artifact store, keyed by user_id, on an emptyDir. The one memory
    tier a returning user was expected to get back did not outlive a restart.

    Replica counts stay at 1 deliberately; see test_e6_09_databases_do_not_claim_ha.
    """
    path = _template_for_component(component)
    assert path is not None, f"no chart template declares component {component!r}"
    text = _read(path)
    assert re.search(r"^\s*kind:\s*StatefulSet\s*$", text, re.MULTILINE), (
        f"{path.name} is no longer a StatefulSet -- re-review E6.09"
    )
    assert re.search(r"^\s*volumeClaimTemplates:\s*$", text, re.MULTILINE), (
        f"{path.name} no longer claims its own volume -- its data would not "
        f"survive the pod being rescheduled"
    )
    assert re.search(r"^\s*serviceName:\s*", text, re.MULTILINE), (
        f"{path.name} is a StatefulSet without a serviceName"
    )


def test_e6_09_redis_enables_the_append_only_file() -> None:
    """A volume alone is not durability.

    With RDB snapshots only (the redis:7 default), an unclean stop discards
    every write since the last snapshot -- up to an hour of schema cache and
    remembered preferences. appendfsync everysec bounds that to one second.
    """
    text = _read(CHART_ROOT / "templates" / "redis.yaml")
    assert "--appendonly" in text and "everysec" in text, (
        "redis.yaml no longer enables the append-only file"
    )


def test_e6_09_databases_do_not_claim_high_availability() -> None:
    """Single-writer stores stay at one replica.

    Postgres, Redis and Chroma cannot be made highly available by raising a
    replica count: three replicas of these StatefulSets are three independent
    empty stores, not one available one. Real HA needs replication the database
    understands (CloudNativePG, Redis Sentinel), which this chart does not run.
    Surviving a node failure is the StorageClass's job instead.
    """
    for component in sorted(DURABLE_STATEFULSETS):
        text = _read(_template_for_component(component))
        replicas = re.search(r"^\s*replicas:\s*(\S+)\s*$", text, re.MULTILINE)
        assert replicas and replicas.group(1) == "1", (
            f"{component} declares replicas={replicas.group(1) if replicas else None}. "
            f"These stores are single-writer -- extra replicas are separate empty "
            f"databases, not availability. Use a managed service instead."
        )


def test_e6_09_every_claim_honours_the_chart_storage_class() -> None:
    """No template hardcodes a StorageClass name.

    supabase.yaml defaulted two claims to "standard", which exists on kind and
    GKE and on little else; on a cluster without it those PVCs sit Pending for
    ever. Every claim now resolves through storage.className so one value moves
    the whole chart onto replicated storage (longhorn, rook-ceph-block).
    """
    offenders = []
    # templates/ only. values-gke.yaml naming standard-rwo is the whole point of
    # a cloud overlay, and values.yaml's "" is the documented "use the default".
    for path in (p for p in _chart_files() if p.parent.name == "templates"):
        for match in re.finditer(r"^\s*storageClassName:\s*(\S.*)$", _read(path), re.MULTILINE):
            value = match.group(1).strip()
            if not value.startswith(("{{", '{{-')):
                offenders.append(f"{path.name}: {value}")
    assert not offenders, f"hardcoded StorageClass names: {offenders}"


def test_e6_09_pins_which_templates_claim_durable_storage() -> None:
    """The set of standalone PVCs is fixed; new ones are a decision, not a drift.

    redis/chroma/postgres moved to volumeClaimTemplates and no longer appear
    here. mcp, seaweedfs and minio keep standalone claims on purpose -- see
    DURABLE_STANDALONE_PVCS. milvus is off by default and brings its own.

    seaweedfs is the in-cluster object store; minio is the same store it replaced,
    retained values-gated for one release so an on-prem install can roll back.
    Both claims carry helm.sh/resource-policy: keep, because losing either means
    losing uploaded datasets and MLflow artifacts rather than a cache.
    """
    with_pvc = {
        str(p.relative_to(CHART_ROOT)).replace("\\", "/")
        for p in _chart_files()
        if re.search(r"^\s*kind:\s*PersistentVolumeClaim\s*$", _read(p), re.MULTILINE)
    }
    # milvus, supabase and local-llm are all off by default and bring their own
    # claims; they are listed so enabling one is not mistaken for drift.
    expected = DURABLE_STANDALONE_PVCS | {
        "templates/milvus.yaml", "templates/supabase.yaml", "templates/local-llm.yaml",
    }
    assert with_pvc == expected, (
        f"the set of templates claiming durable storage changed: {sorted(with_pvc)} -- "
        "re-review E6.09 and update this pin deliberately"
    )


# --------------------------------------------------------------------------- E7.09
def test_e7_09_mlflow_backend_is_chart_managed() -> None:
    """Fresh installs include an HTTP MLflow server with a remote artifact store."""
    template = CHART_ROOT / "templates" / "mlflow.yaml"
    assert template.is_file(), "chart has no MLflow Deployment"
    text = _read(template)
    for token in (
        "kind: Deployment",
        "kind: Service",
        "MLFLOW_BACKEND_STORE_URI",
        "MLFLOW_S3_ENDPOINT_URL",
        "--artifacts-destination",
    ):
        assert token in text, f"mlflow.yaml is missing {token}"
    assert "--default-artifact-root" not in text, (
        "proxied artifact mode must use --artifacts-destination without a direct-client root"
    )
    assert "MLFLOW_TRACKING_URI" in _read(CHART_ROOT / "templates" / "configmap.yaml")
    assert "MLFLOW_BACKEND_STORE_URI" in _read(CHART_ROOT / "templates" / "secret.yaml")


def _run_mlflow_entrypoint(script: str, tmp_path: pathlib.Path, fail_db: bool = False):
    """Run the rendered MLflow container script with a stub `mlflow` on PATH.

    The stub records each invocation's argv on one line and exits 1 for
    `mlflow db ...` when fail_db is set. Returns (returncode, recorded calls).
    """
    import subprocess

    bindir = tmp_path / "bin"
    bindir.mkdir(exist_ok=True)
    log = tmp_path / "calls.log"
    stub = bindir / "mlflow"
    stub.write_text(
        '#!/bin/sh\n'
        f'echo "$*" >> "{log}"\n'
        'if [ "$1" = db ] && [ -n "$STUB_FAIL_DB" ]; then exit 1; fi\n'
        'exit 0\n'
    )
    stub.chmod(0o755)
    log.write_text("")
    env = {
        "PATH": f"{bindir}:{os.environ.get('PATH', '/usr/bin:/bin')}",
        "MLFLOW_BACKEND_STORE_URI": "postgresql://mlflow@db:5432/mlflow",
        "MLFLOW_ARTIFACTS_DESTINATION": "s3://bucket/mlflow-artifacts",
        "MLFLOW_PORT": "5000",
        "MLFLOW_WORKERS": "1",
        "MLFLOW_ALLOWED_HOSTS": "localhost",
    }
    if fail_db:
        env["STUB_FAIL_DB"] = "1"
    run = subprocess.run(["/bin/sh", "-c", script], env=env, capture_output=True, text=True)
    return run.returncode, [line for line in log.read_text().splitlines() if line]


def test_mlflow_migrates_schema_before_serving(tmp_path) -> None:
    """The MLflow pod runs `mlflow db upgrade` on every start, before the server.

    A newer mlflow in the API image meets a tracking database at the old alembic
    head. MLflow migrates by itself only when the release adds tables; for one
    that only alters existing tables the server refuses to start. The step must
    come first, must stop the container when it fails, and must be the
    idempotent upgrade -- nothing that stamps, downgrades or runs only once.
    """
    code, docs, err = _render()
    assert code == 0, err
    mlflow = next(d for d in docs if d.get("kind") == "Deployment"
                  and d["metadata"]["labels"].get("app.kubernetes.io/component") == "mlflow")
    container = mlflow["spec"]["template"]["spec"]["containers"][0]
    assert container["command"] == ["/bin/sh", "-c"], container["command"]
    script = container["args"][0]
    db_calls = re.findall(r"mlflow db (\S+)", script)
    assert db_calls == ["upgrade"], f"the only schema step must be `mlflow db upgrade`: {db_calls}"

    uri = "postgresql://mlflow@db:5432/mlflow"
    for attempt in (1, 2):  # every start runs the same two steps, in the same order
        rc, calls = _run_mlflow_entrypoint(script, tmp_path)
        assert rc == 0, (attempt, calls)
        assert len(calls) == 2, (attempt, calls)
        assert calls[0] == f"db upgrade {uri}", (attempt, calls)
        assert calls[1].startswith(f"server --backend-store-uri {uri} "), (attempt, calls)

    rc, calls = _run_mlflow_entrypoint(script, tmp_path, fail_db=True)
    assert rc != 0 and calls == [f"db upgrade {uri}"], (
        f"a failed migration must stop the container before `mlflow server`: rc={rc} calls={calls}"
    )


# --------------------------------------------------------------------------- E11.10
@pytest.mark.defect
@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT E11.10 (P0): the chart ships no DEFAULT-DENY NetworkPolicy, so Ray workers "
        "executing LLM-generated user code have unrestricted network access to redis (no auth), "
        "postgres, chroma, supabase-db and the internet - a data-plane bypass that route-level "
        "auth never sees. Narrowed by the SeaweedFS migration, which added the chart's FIRST "
        "NetworkPolicy (templates/seaweedfs.yaml, ingress restricted to the S3 port) - so the "
        "'zero NetworkPolicy manifests' half of this defect is fixed and the first assertion "
        "below now passes. What remains is the default-deny baseline, which that component "
        "policy does not and should not provide. Remove this xfail when fixed."
    ),
)
def test_e11_10_chart_ships_default_deny_networkpolicy() -> None:
    """The chart must ship a default-deny NetworkPolicy (empty podSelector, both policyTypes)."""
    policies = [p for p in _chart_files() if _NETWORK_POLICY_RE.search(_read(p))]
    assert policies, "no NetworkPolicy manifest in the chart"
    default_deny = [
        p for p in policies
        if re.search(r"^\s*podSelector:\s*\{\}\s*$", _read(p), re.MULTILINE)
        and "Ingress" in _read(p) and "Egress" in _read(p)
    ]
    assert default_deny, f"NetworkPolicies exist but none is default-deny: {[p.name for p in policies]}"


# --------------------------------------------------------------------------- E11.12
@pytest.mark.defect
@pytest.mark.parametrize("component", ["langgraph", "ui"])
@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT E11.12 (P1): the langgraph pod (deploy/helm/avaloka/templates/langgraph.yaml:27) and "
        "the Streamlit ui pod (deploy/helm/avaloka/templates/ui.yaml:23) run under the SAME "
        "ServiceAccount the API uses, whose Role grants ray.io rayjobs/rayservices create+delete and "
        "pods/log read (rbac.yaml:15-19), and automountServiceAccountToken is never disabled - so "
        "generated code executing in those pods inherits a token that can schedule arbitrary "
        "containers. Remove this xfail when fixed."
    ),
)
def test_e11_12_untrusted_pods_do_not_inherit_the_ray_privileged_token(component: str) -> None:
    """The langgraph/ui pods use a distinct no-privilege SA or set automountServiceAccountToken: false."""
    path = _template_for_component(component)
    assert path is not None, f"no chart template declares component {component!r}"
    text = _read(path)
    assert not _SHARED_SA_RE.search(text) or _AUTOMOUNT_OFF_RE.search(text), (
        f"{path.name} runs under the shared privileged ServiceAccount with an auto-mounted token"
    )


def test_e11_12_pins_api_role_grants_ray_job_lifecycle() -> None:
    """Pins that the chart Role grants ray.io CRUD + pods/log read (line scan of the Role template).

    Pins the Day-0 decision that the API may schedule and delete RayJobs/RayServices.
    Narrowing the Role is the fix path for E11.12; widening it must be deliberate.
    """
    path = next((p for p in _chart_files() if re.search(r"^\s*kind:\s*Role\s*$", _read(p), re.MULTILINE)), None)
    assert path is not None, "chart ships no Role"
    text = _read(path)
    assert 'apiGroups: ["ray.io"]' in text
    assert '"rayjobs"' in text and '"rayservices"' in text
    assert '"create"' in text and '"delete"' in text
    assert '"pods/log"' in text


# --------------------------------------------------------------------------- E14.06
def test_e14_06_pins_legacy_charts_ship_beside_the_real_chart() -> None:
    """Pins that deploy/avaloka and deploy/avaloka-router still exist next to deploy/helm/avaloka.

    Pins the undecided cleanup: deleting the legacy charts (or keeping them) is a
    product call; this test just makes their presence explicit.
    """
    present = [str(d.relative_to(REPO_ROOT)).replace("\\", "/") for d in LEGACY_CHART_DIRS if d.is_dir()]
    assert present == ["deploy/avaloka", "deploy/avaloka-router"]


@pytest.mark.defect
@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT E14.06 (P2): deploy/README.md documents the legacy chart first as a live install path "
        "(deploy/avaloka/run.sh at README.md:6, before any mention of the real chart deploy/helm/avaloka) "
        "with no deprecation marker, so an operator following the README installs the superseded stack. "
        "Remove this xfail when fixed."
    ),
)
def test_e14_06_readme_leads_with_the_real_chart() -> None:
    """deploy/README.md either mentions the real chart before the legacy one or marks the legacy path deprecated."""
    assert DEPLOY_README.is_file(), f"missing {DEPLOY_README}"
    text = _read(DEPLOY_README)
    legacy_at = text.find("deploy/avaloka/run.sh")
    real_at = text.find("helm/avaloka")
    assert legacy_at != -1 and real_at != -1, "README no longer references both charts — revisit this test"
    leads_with_real = real_at < legacy_at
    deprecation_banner = bool(_DEPRECATION_RE.search(text[:legacy_at]))
    assert leads_with_real or deprecation_banner, (
        "README presents the legacy chart first with no deprecation marker"
    )


# --------------------------------------------------------------------------- E14.10
@pytest.mark.defect
@pytest.mark.parametrize("overlay", list(NON_DEV_OVERLAYS))
@pytest.mark.xfail(
    strict=True,
    reason=(
        "DEFECT E14.10 (P2): every non-dev overlay under deploy/helm/avaloka/values/ pins image.tag: "
        "latest (values-gke.yaml:7, values-eks.yaml:6, values-aks.yaml:6, values-onprem.yaml:6), and the "
        "base values.yaml does the same for avaloka-api and the UI image - a cluster pull tomorrow can "
        "run different code than this plan certified. Remove this xfail when fixed."
    ),
)
def test_e14_10_non_dev_overlay_pins_an_immutable_image(overlay: str) -> None:
    """Cluster-targeted overlays must pin the image by digest or an immutable tag, never a floating one."""
    path = OVERLAY_DIR / overlay
    if not path.is_file():
        pytest.skip(f"overlay {overlay} not present at {path}")
    image = _load_values(path).get("image") or {}
    repository = str(image.get("repository", ""))
    tag = str(image.get("tag", ""))
    assert _is_immutable_image(repository, tag), f"{overlay} floats on {repository}:{tag}"


def test_e14_10_pins_ray_manifests_use_mutable_image_tags() -> None:
    """Pins that both KubeRay manifests reference avaloka-ray:latest (regex scan of deploy/helm/ray/).

    Pins the undecided decision that the Ray runtime image is unpinned; the overlay
    leg (test_e14_10_non_dev_overlay_pins_an_immutable_image) covers the app image,
    and this pin makes the Ray side fail loudly when someone pins one but not the other.

    Only KubeRay manifests (a RayCluster, RayJob or RayService document) carry the
    Ray runtime image. Other manifests in the folder, such as the dashboard's
    nginx proxy (ray_dashboard_proxy.yaml), run other images and are not this pin.
    """
    if not RAY_MANIFEST_DIR.is_dir():
        pytest.skip(f"no KubeRay manifests at {RAY_MANIFEST_DIR}")
    kuberay_kind = re.compile(r"^kind:\s*(?:RayCluster|RayJob|RayService)\s*$", re.MULTILINE)
    manifests = sorted(p for p in RAY_MANIFEST_DIR.glob("*.yaml") if kuberay_kind.search(_read(p)))
    names = [p.name for p in manifests]
    assert {"raycluster.yaml", "rayservice.yaml"} <= set(names), f"KubeRay manifests found: {names}"
    for path in manifests:
        text = _read(path)
        if "containers:" not in text:
            # A Service-only manifest (ray_dashboard_nodeport.yaml, the kind-only
            # dashboard NodePort) runs no container and pins no image.
            continue
        images = re.findall(r"^\s*(?:- )?image:\s*(\S+)\s*$", text, re.MULTILINE)
        assert images, f"{path.name} declares no container image"
        assert set(images) == {"avaloka-ray:latest"}, f"{path.name} image set changed: {sorted(set(images))}"


# ── Avaloka's own images must be pullable from somewhere ───────────────────

def test_avaloka_images_are_registry_qualified():
    """A bare `avaloka-api:latest` resolves to Docker Hub, where it does not exist.

    That worked on kind -- `make images` side-loads onto the node and
    pullPolicy IfNotPresent then never pulls -- and failed on every cluster
    that cannot side-load, with ImagePullBackOff. kind is exactly the
    environment in which the problem is invisible, which is why it survived to
    the release branch.

    Only Avaloka's own images are checked. Third-party references like
    `chromadb/chroma` or `supabase/postgres` are namespaced Docker Hub images
    and pull perfectly well unqualified.
    """
    from pathlib import Path

    import yaml

    values = yaml.safe_load(
        (Path(__file__).parent.parent.parent / "deploy/helm/avaloka/values.yaml").read_text()
    )

    refs: list[tuple[str, str]] = []

    def walk(node, path=""):
        if isinstance(node, dict):
            for key in ("repository", "image"):
                if isinstance(node.get(key), str):
                    refs.append((path or key, node[key]))
            for key, value in node.items():
                walk(value, f"{path}.{key}" if path else key)
        elif isinstance(node, list):
            for index, item in enumerate(node):
                walk(item, f"{path}[{index}]")

    walk(values)
    assert refs, "no image references found; the walk is wrong, not the chart"

    ours = [(where, ref) for where, ref in refs
            if ref.split(":")[0].split("/")[-1].startswith("avaloka")]
    assert ours, "expected the chart to reference at least one Avaloka image"

    unqualified = [f"{where}: {ref}" for where, ref in ours
                   if "." not in ref.split("/")[0]]
    assert not unqualified, (
        "Avaloka images must name a registry, or they resolve to Docker Hub and "
        "fail with ImagePullBackOff on any cluster that cannot side-load: "
        + "; ".join(unqualified)
    )


# --------------------------------------------------------------------------- lineage store
# These render the chart. A scan of template text passes when the key sits
# inside a conditional that never fires; what matters is what a pod is handed.
_LINEAGE_URL = "postgresql://lineage@lineage-db:5432/lineage"


def _render(*args: str):
    """`helm template` -> (returncode, parsed documents, stderr)."""
    import shutil
    import subprocess

    import yaml

    helm = shutil.which("helm")
    if helm is None:
        # A skip reads as a pass in a summary line. That is tolerable on a
        # laptop and not on the run that gates a merge: the secret-material
        # checks in test_c1 went unexercised for weeks exactly this way, when a
        # missing `git` became a skip.
        message = "helm is not installed; the rendered-chart lineage checks did not run"
        if os.environ.get("CI", "").strip().lower() not in ("", "0", "false"):
            pytest.fail(message + ". CI is set, so this is a failure rather than a skip.")
        pytest.skip(message)
    run = subprocess.run([helm, "template", "avaloka", str(CHART_ROOT), *args],
                         capture_output=True, text=True)
    docs = [d for d in yaml.safe_load_all(run.stdout) if d] if run.returncode == 0 else []
    return run.returncode, docs, run.stderr


def _one(docs, kind: str, suffix: str) -> dict:
    """The object named <release><suffix>; the release here is `avaloka`."""
    found = [d for d in docs if d.get("kind") == kind and d["metadata"]["name"] == "avaloka" + suffix]
    assert len(found) == 1, f"expected one {kind} avaloka{suffix}, got {len(found)}"
    return found[0]


def _env_sources(docs) -> dict:
    """workload name -> the ConfigMap and Secret names its containers load whole."""
    out = {}
    for doc in docs:
        if doc.get("kind") not in ("Deployment", "StatefulSet"):
            continue
        names = set()
        for container in doc["spec"]["template"]["spec"]["containers"]:
            for source in container.get("envFrom") or []:
                names.add((source.get("configMapRef") or source.get("secretRef") or {}).get("name"))
        out[doc["metadata"]["name"]] = names
    return out


def test_lineage_default_install_gives_every_graph_compiling_pod_the_same_database() -> None:
    """Lineage is recorded by the API pod and read by the LangGraph pod, or the reverse.

    The store was a file under $HOME, so each pod kept its own and neither could
    answer for the other. It is now wherever AVALOKA_LINEAGE_DB_URL or
    POSTGRES_URL points (app/core/lineage.py), which only helps if every pod
    that compiles the graph is handed the same value.
    """
    code, docs, err = _render()
    assert code == 0, err
    config = _one(docs, "ConfigMap", "-config")
    secret = _one(docs, "Secret", "-secrets")
    assert config["data"]["POSTGRES_URL"].startswith("postgresql://")
    assert "AVALOKA_LINEAGE" not in config["data"], "on by default: no off switch rendered"
    assert "AVALOKA_LINEAGE_DB_URL" not in secret["stringData"]

    sources = _env_sources(docs)
    wanted = {config["metadata"]["name"], secret["metadata"]["name"]}
    graph_pods = {name for name in sources
                  if name == "avaloka" or name.endswith(("-langgraph", "-celery", "-celery-redbeat"))}
    assert {n.removeprefix("avaloka") for n in graph_pods} == {
        "", "-langgraph", "-celery", "-celery-redbeat"}, sorted(sources)
    for name in graph_pods:
        assert wanted <= sources[name], f"{name} is not handed the lineage database: {sources[name]}"


def test_lineage_switch_and_dedicated_url_reach_the_rendered_objects() -> None:
    code, docs, err = _render("--set", "lineage.enabled=false")
    assert code == 0, err
    assert _one(docs, "ConfigMap", "-config")["data"]["AVALOKA_LINEAGE"] == "off"

    code, docs, err = _render("--set-string", f"lineage.databaseUrl={_LINEAGE_URL}")
    assert code == 0, err
    assert _one(docs, "Secret", "-secrets")["stringData"]["AVALOKA_LINEAGE_DB_URL"] == _LINEAGE_URL
    config = _one(docs, "ConfigMap", "-config")["data"]
    assert "AVALOKA_LINEAGE_DB_URL" not in config, "a database URL belongs in the Secret"
    assert _LINEAGE_URL not in str(config)


def test_lineage_url_with_an_existing_secret_is_a_render_error_not_a_silent_drop() -> None:
    """existingSecret means the chart renders no Secret, so the URL would reach no pod."""
    code, docs, err = _render("--set", "existingSecret=ops-managed")
    assert code == 0, err
    assert not [d for d in docs if d.get("kind") == "Secret" and d["metadata"]["name"] == "avaloka-secrets"]

    code, _, err = _render("--set", "existingSecret=ops-managed",
                           "--set-string", f"lineage.databaseUrl={_LINEAGE_URL}")
    assert code != 0, "the URL was dropped without a word"
    assert "lineage.databaseUrl" in err and "AVALOKA_LINEAGE_DB_URL" in err


def _outcome(call) -> str:
    """'failed' or 'skipped'. pytest.raises cannot be used for this: a Skipped
    raised inside it escapes and marks the calling test skipped, which is the
    very outcome under test."""
    try:
        call()
    except pytest.fail.Exception:
        return "failed"
    except pytest.skip.Exception:
        return "skipped"
    return "ran"


def test_rendered_chart_checks_fail_rather_than_skip_on_ci_without_helm(monkeypatch) -> None:
    import shutil

    monkeypatch.setattr(shutil, "which", lambda name: None)
    monkeypatch.setenv("CI", "true")
    assert _outcome(_render) == "failed"
    monkeypatch.delenv("CI")
    assert _outcome(_render) == "skipped"


def test_lineage_chart_defaults() -> None:
    """Runs without helm. The floor under the rendered checks above, not a substitute."""
    values = _load_values(CHART_ROOT / "values.yaml")
    assert values["lineage"] == {"enabled": True, "databaseUrl": ""}
    assert values["postgres"]["enabled"] is True, (
        "the default install must give lineage a database, or it ships switched off")


# --------------------------------------------------------------------------- celery identity
# The celery worker runs as its own KSA, so the app KSA's Workload Identity
# annotation never reached it, and scheduled RayJobs (KubeRay mode) were
# denied by its Role.
_GKE_OVERLAY = CHART_ROOT / "values" / "values-gke.yaml"
_GKE_APP_OVERLAY = CHART_ROOT / "values" / "values-gke-app.yaml"


def _celery_rules(docs) -> list:
    return _one(docs, "Role", "-celery")["rules"]


def _grants(rules, group: str, resource: str, verb: str) -> bool:
    return any(group in r.get("apiGroups", []) and resource in r.get("resources", [])
               and verb in r.get("verbs", []) for r in rules)


def test_celery_ksa_carries_its_own_workload_identity_annotation() -> None:
    code, docs, err = _render()
    assert code == 0, err
    assert not _one(docs, "ServiceAccount", "-celery")["metadata"].get("annotations")

    # test.avaloka.ai renders values-gke.yaml; app.avaloka.ai layers
    # values-gke-app.yaml on top and must not inherit the test account.
    for overlays, account in [((_GKE_OVERLAY,), "avaloka-test-celery@"),
                              ((_GKE_OVERLAY, _GKE_APP_OVERLAY), "avaloka-celery@")]:
        code, docs, err = _render(*[a for o in overlays for a in ("-f", str(o))])
        assert code == 0, err
        celery = _one(docs, "ServiceAccount", "-celery")["metadata"].get("annotations") or {}
        app = _one(docs, "ServiceAccount", "")["metadata"].get("annotations") or {}
        assert celery.get("iam.gke.io/gcp-service-account", "").startswith(account), (overlays, celery)
        assert celery["iam.gke.io/gcp-service-account"] != app.get("iam.gke.io/gcp-service-account")
        worker = _one(docs, "Deployment", "-celery")["spec"]["template"]["spec"]
        assert worker["serviceAccountName"] == "avaloka-celery"


def test_celery_role_can_run_scheduled_rayjobs_and_the_switch_removes_it() -> None:
    code, docs, err = _render()
    assert code == 0, err
    rules = _celery_rules(docs)
    # ray_job_runner.py: kubectl apply (ConfigMap + RayJob), get rayjob, logs,
    # delete configmap.
    for group, resource, verb in [("ray.io", "rayjobs", "create"), ("ray.io", "rayjobs", "patch"),
                                  ("ray.io", "rayjobs", "get"), ("", "configmaps", "create"),
                                  ("", "configmaps", "delete"), ("", "pods/log", "get")]:
        assert _grants(rules, group, resource, verb), (group, resource, verb)
    # Training on the shared RayCluster runs from the worker too
    # (app/infra/ray_training_job.py, ray_reaper.py): it deletes finished and
    # cancelled RayJobs (no TTL is allowed on a job that keeps its cluster), and
    # lists, re-applies, scales and deletes the shared RayCluster. The first live
    # run (2026-11-28) stopped at 403 "cannot list resource rayclusters" without
    # these. The RayService stays the API's alone.
    assert _grants(rules, "ray.io", "rayjobs", "delete"), "the worker reaps finished training RayJobs"
    for verb in ("get", "list", "watch", "create", "patch", "delete"):
        assert _grants(rules, "ray.io", "rayclusters", verb), ("rayclusters", verb)
    assert not any("rayservices" in r.get("resources", []) for r in rules), "the worker never manages the RayService"

    code, docs, err = _render("--set", "celery.rbac.rayJobs=false")
    assert code == 0, err
    rules = _celery_rules(docs)
    assert not _grants(rules, "ray.io", "rayjobs", "create")
    assert not any("rayclusters" in r.get("resources", []) for r in rules), "the switch removes the cluster grant too"
    assert not _grants(rules, "", "configmaps", "create")
    assert _grants(rules, "", "pods/exec", "create"), "the executor-pod grant must survive the switch"


def test_gke_test_and_production_use_separate_buckets() -> None:
    """Each instance's data, MLflow artifacts and celery identity share one bucket.

    The celery service accounts are granted only on their own instance's bucket,
    so production inheriting the test bucket would fail with permission denied
    (or, worse, write production artifacts into test).
    """
    for overlays, bucket in [((_GKE_OVERLAY,), "avaloka-test-user-filestore"),
                             ((_GKE_OVERLAY, _GKE_APP_OVERLAY), "avaloka-app-user-filestore")]:
        code, docs, err = _render(*[a for o in overlays for a in ("-f", str(o))])
        assert code == 0, err
        config = _one(docs, "ConfigMap", "-config")["data"]
        assert bucket in str(config), (overlays, {k: v for k, v in config.items() if "BUCKET" in k})
        mlflow = next(d for d in docs if d.get("kind") == "Deployment"
                      and d["metadata"]["labels"].get("app.kubernetes.io/component") == "mlflow")
        env = {e["name"]: e.get("value") for e in mlflow["spec"]["template"]["spec"]["containers"][0]["env"]}
        assert env["MLFLOW_ARTIFACTS_DESTINATION"] == f"gs://{bucket}/mlflow-artifacts", (overlays, env)
        rendered = "\n".join(str(d) for d in docs)
        other = ({"avaloka-test-user-filestore", "avaloka-app-user-filestore"} - {bucket}).pop()
        assert other not in rendered and "gs://avaloka-user-filestore" not in rendered, overlays


# The hosted instances and the overlays they install with (deploy/README.md,
# "Two GKE instances"; deploy/gcp-lb-prereqs.sh): test = values-gke.yaml,
# production = values-gke.yaml + values-gke-app.yaml.
_HOSTED_OVERLAYS = {"values-gke.yaml", "values-gke-app.yaml"}


def test_plain_chart_declares_self_hosted() -> None:
    """AVALOKA_DEPLOYMENT (app/core/editions.declared_deployment) is self_hosted by default."""
    assert _load_values(CHART_VALUES)["config"]["deployment"] == "self_hosted"
    code, docs, err = _render()
    assert code == 0, err
    assert _one(docs, "ConfigMap", "-config")["data"]["AVALOKA_DEPLOYMENT"] == "self_hosted"


@pytest.mark.parametrize("overlays", [(_GKE_OVERLAY,), (_GKE_OVERLAY, _GKE_APP_OVERLAY)],
                         ids=["test", "production"])
def test_hosted_instances_declare_avaloka_hosted(overlays) -> None:
    """The chart default is self_hosted, so each hosted instance's overlay must say
    avaloka_hosted; without it an upgrade from that overlay runs the service with
    no plan gates. Each hosted overlay states it itself, so neither depends on the other."""
    for overlay in overlays:
        declared = (_load_values(overlay).get("config") or {}).get("deployment")
        assert declared == "avaloka_hosted", f"{overlay.name} does not declare config.deployment: avaloka_hosted"
    code, docs, err = _render(*[a for o in overlays for a in ("-f", str(o))])
    assert code == 0, err
    assert _one(docs, "ConfigMap", "-config")["data"]["AVALOKA_DEPLOYMENT"] == "avaloka_hosted", overlays


def test_only_the_hosted_overlays_declare_avaloka_hosted() -> None:
    """The other overlays are for operators' own clusters, which pay their own bill."""
    for overlay in sorted(OVERLAY_DIR.glob("*.yaml")):
        if overlay.name in _HOSTED_OVERLAYS:
            continue
        declared = (_load_values(overlay).get("config") or {}).get("deployment")
        assert declared in (None, "self_hosted"), f"{overlay.name} declares {declared!r}"


def _provisioner_argv(provider) -> list:
    """The helm argv `make up` (app/infra/deploy_stack.deploy_avaloka) would run."""
    from unittest.mock import patch

    from app.infra import deploy_stack

    with patch.object(deploy_stack, "run_command") as run:
        run.return_value = {"step_name": "x", "status": "SUCCESS", "message": "", "details": ""}
        deploy_stack.deploy_avaloka(provider=provider)
    assert run.called, "deploy_avaloka did not invoke run_command"
    return list(run.call_args.args[0])


def _values_args(argv: list) -> list:
    """Only what decides the rendered values: every -f / --set / --set-string pair."""
    out = []
    for i, arg in enumerate(argv[:-1]):
        if arg in ("-f", "--values", "--set", "--set-string"):
            out += [arg, argv[i + 1]]
    return out


@pytest.mark.parametrize("provider", ["gcp", "aws", "azure", "local"])
def test_the_self_hosted_provisioner_declares_self_hosted(monkeypatch, provider) -> None:
    """`make up PROVIDER=gcp` applies values-gke.yaml, which a hosted service also uses
    and which declares avaloka_hosted. An install made by the provisioner is the
    operator's own: rendered with exactly its overlays and flags, it is self_hosted."""
    monkeypatch.delenv("GCP_PROJECT_ID", raising=False)
    args = _values_args(_provisioner_argv(provider))
    if provider == "gcp":
        assert str(_GKE_OVERLAY) in args, "the GKE provisioner no longer applies values-gke.yaml"
    code, docs, err = _render(*args)
    assert code == 0, err
    assert _one(docs, "ConfigMap", "-config")["data"]["AVALOKA_DEPLOYMENT"] == "self_hosted", args


def _readme_gke_install_args() -> list:
    """The self-hosted GKE install command in deploy/README.md ("GCP — first deploy"),
    exactly as written: the fenced command that applies values-gke.yaml for MY_PROJECT."""
    import shlex

    blocks = re.findall(r"```bash\n(.*?)```", _read(DEPLOY_README), re.S)
    cmds = [b for b in blocks if "helm upgrade --install" in b and "values-gke.yaml" in b and "MY_PROJECT" in b]
    assert len(cmds) == 1, f"expected one self-hosted GKE install command in deploy/README.md, got {len(cmds)}"
    argv = shlex.split(cmds[0].replace("\\\n", " "))
    args = []
    for i, arg in enumerate(argv[:-1]):
        if arg in ("-f", "--values"):
            args += [arg, str(REPO_ROOT / argv[i + 1])]
        elif arg in ("--set", "--set-string"):
            args += [arg, argv[i + 1]]
    return args


def test_the_readme_self_hosted_gke_command_declares_self_hosted() -> None:
    """deploy/README.md's GKE install (a MY_PROJECT placeholder: the reader's own
    cluster) applies values-gke.yaml, which declares avaloka_hosted; as written it
    must render self_hosted."""
    args = _readme_gke_install_args()
    assert str(_GKE_OVERLAY) in args, args
    code, docs, err = _render(*args)
    assert code == 0, err
    assert _one(docs, "ConfigMap", "-config")["data"]["AVALOKA_DEPLOYMENT"] == "self_hosted", args
