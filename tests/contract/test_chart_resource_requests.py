"""The chart's resource requests, and LangSmith tracing, asserted on ``helm template``.

Autopilot bills on requests, and a container with none is billed 500m CPU and
2Gi. So the contract is on the rendered manifests: every container the chart
renders states a request, the CPU:memory ratio is one Autopilot will not
rewrite (1:1 to 1:6.5 vCPU:GiB), the sized components carry the values below,
and Celery's memory is exactly what it was.
"""
from __future__ import annotations

import os
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CHART = REPO / "deploy" / "helm" / "avaloka"
RAY = REPO / "deploy" / "helm" / "ray" / "raycluster.yaml"

EVERYTHING_ON = tuple(
    arg
    for key in (
        "celery.enabled", "mcp.enabled", "executeService.enabled",
        "modelServer.enabled", "mlflow.enabled", "milvus.enabled",
        "webui.enabled", "ui.enabled", "supabase.enabled",
        "ops.backfillCeleryResults.enabled", "langgraph.enabled",
    )
    for arg in ("--set", f"{key}=true")
) + ("--set", "supabase.requireOwnCredentials=false")

#: component (Deployment/StatefulSet name suffix, container) -> (cpu millicores, memory MiB)
SIZED = {
    ("supabase-auth", "gotrue"): (50, 64),
    ("supabase-rest", "postgrest"): (100, 512),
    ("supabase-storage", "storage"): (50, 128),
    ("supabase-kong", "kong"): (50, 256),
    ("supabase-email-templates", "nginx"): (50, 64),
    ("supabase-db", "db"): (100, 512),
    ("chroma", "chroma"): (50, 64),
    ("postgres", "postgres"): (50, 192),
    ("mcp", "mcp"): (50, 192),
    ("celery-executor", "executor"): (50, 128),
}

#: Today's Celery memory, request and limit. Raising the limit is an owner decision.
CELERY_MEMORY = {"request": 512, "limit": 2048}

#: Deployments whose pods run the agent graph.
AGENT_POD_SUFFIXES = ("celery", "celery-redbeat", "celery-executor", "langgraph", "mcp")


def _helm_template(*args: str) -> list[dict]:
    helm = shutil.which("helm")
    if helm is None:
        message = "helm is not installed, so the rendered requests cannot be checked"
        if os.environ.get("CI") or os.environ.get("AVALOKA_REQUIRE_HELM"):
            pytest.fail(message + "; install helm in this pipeline")
        pytest.skip(message)
    run = subprocess.run(
        [helm, "template", "avaloka", str(CHART), *args],
        capture_output=True, text=True, timeout=180,
    )
    assert run.returncode == 0, f"helm template failed:\n{run.stderr}"
    return [d for d in yaml.safe_load_all(run.stdout) if isinstance(d, dict)]


def _mib(q) -> float:
    q = str(q)
    for suffix, mult in (("Gi", 1024), ("Mi", 1), ("Ki", 1 / 1024), ("G", 953.674), ("M", 0.95367)):
        if q.endswith(suffix):
            return float(q[: -len(suffix)]) * mult
    return float(q) / (1024 * 1024)


def _milli(q) -> float:
    q = str(q)
    return float(q[:-1]) if q.endswith("m") else float(q) * 1000


def _containers(docs):
    for d in docs:
        if d["kind"] not in ("Deployment", "StatefulSet"):
            continue
        spec = d["spec"]["template"]["spec"]
        for c in spec.get("containers", []):
            yield d["metadata"]["name"], c


def _by_component(docs):
    out = {}
    for name, c in _containers(docs):
        out[(name.removeprefix("avaloka-"), c["name"])] = c
    return out


@pytest.fixture(scope="module")
def default_docs():
    return _helm_template(*EVERYTHING_ON)


def test_every_container_states_a_request(default_docs):
    missing = [
        f"{n}/{c['name']}" for n, c in _containers(default_docs)
        if not (c.get("resources") or {}).get("requests")
    ]
    assert not missing, f"no request, so Autopilot bills 500m/2Gi each: {missing}"


@pytest.mark.parametrize(
    "overlay", [None, "values/values-gke.yaml", "values/values-gke-app.yaml",
                "values/values-onprem.yaml", "values/values-minikube.yaml"],
)
def test_cpu_to_memory_ratio_is_inside_autopilots_range(overlay):
    args = list(EVERYTHING_ON)
    if overlay:
        args += ["-f", str(CHART / overlay)]
    bad = []
    for n, c in _containers(_helm_template(*args)):
        req = (c.get("resources") or {}).get("requests") or {}
        if "cpu" not in req or "memory" not in req:
            continue
        gib_per_cpu = (_mib(req["memory"]) / 1024) / (_milli(req["cpu"]) / 1000)
        if not 1.0 <= gib_per_cpu <= 6.5:
            bad.append(f"{n}/{c['name']}: {req['cpu']} / {req['memory']} = 1:{gib_per_cpu:.1f}")
    assert not bad, f"Autopilot would rewrite these requests: {bad}"


def test_sized_components_carry_their_requests(default_docs):
    found = _by_component(default_docs)
    wrong = []
    for (suffix, cname), (cpu, mem) in SIZED.items():
        c = next((v for (n, cn), v in found.items() if cn == cname and n.endswith(suffix)), None)
        assert c is not None, f"{suffix}/{cname} is not rendered"
        req = (c.get("resources") or {}).get("requests") or {}
        got = (_milli(req.get("cpu", 0)), _mib(req.get("memory", 0)))
        if got != (cpu, mem):
            wrong.append(f"{suffix}/{cname}: {got} != {(cpu, mem)}")
    assert not wrong, wrong


def test_supabase_db_memory_stays_above_where_it_was_killed(default_docs):
    c = next(v for (n, cn), v in _by_component(default_docs).items() if n.endswith("supabase-db") and cn == "db")
    assert _mib(c["resources"]["requests"]["memory"]) >= 0.44 * 1024
    assert _mib(c["resources"]["limits"]["memory"]) >= 1024


def test_celery_memory_is_unchanged(default_docs):
    docs = [d for d in default_docs if d["kind"] == "Deployment" and d["metadata"]["name"].endswith("-celery")]
    assert len(docs) == 1
    res = docs[0]["spec"]["template"]["spec"]["containers"][0]["resources"]
    assert _mib(res["requests"]["memory"]) == CELERY_MEMORY["request"]
    assert _mib(res["limits"]["memory"]) == CELERY_MEMORY["limit"]


def test_ray_autoscaler_sidecar_is_small():
    doc = yaml.safe_load(RAY.read_text())
    req = doc["spec"]["autoscalerOptions"]["resources"]["requests"]
    assert (_milli(req["cpu"]), _mib(req["memory"])) == (50, 256)


# ---- LangSmith tracing -------------------------------------------------------

def _env(c):
    return {e["name"]: e.get("value") for e in c.get("env", []) if "value" in e}


def test_tracing_is_off_in_the_shared_configmap(default_docs):
    cm = next(d for d in default_docs if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-config"))
    assert cm["data"]["LANGSMITH_TRACING"] == "false"
    assert cm["data"]["LANGCHAIN_TRACING_V2"] == "false"


def test_tracing_is_off_on_pods_that_do_not_load_the_configmap(default_docs):
    seen = set()
    for name, c in _containers(default_docs):
        for suffix in ("celery-executor", "mcp"):
            if name.endswith(suffix):
                env = _env(c)
                assert env.get("LANGSMITH_TRACING") == "false", name
                assert env.get("LANGCHAIN_TRACING_V2") == "false", name
                seen.add(suffix)
    assert seen == {"celery-executor", "mcp"}


def test_configmap_reaches_the_agent_graph_pods(default_docs):
    loaders = {
        n for n, c in _containers(default_docs)
        if any(e.get("configMapRef", {}).get("name", "").endswith("-config") for e in c.get("envFrom", []))
    }
    for want in ("avaloka", "avaloka-celery", "avaloka-celery-redbeat", "avaloka-langgraph"):
        assert want in loaders, (want, loaders)


def test_tracing_can_be_turned_on_deliberately():
    docs = _helm_template(*EVERYTHING_ON, "--set", "config.langsmithTracing=true")
    cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"].endswith("-config"))
    assert cm["data"]["LANGSMITH_TRACING"] == "true"
    assert cm["data"]["LANGCHAIN_TRACING_V2"] == "true"
    for name, c in _containers(docs):
        if name.endswith(("celery-executor", "-mcp")):
            assert _env(c)["LANGSMITH_TRACING"] == "true", name
