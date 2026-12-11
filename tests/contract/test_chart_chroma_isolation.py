"""Chroma is fenced off and pinned.

ChromaDB has open critical advisories with no fixed release (SECURITY.md), and
the chart runs its server without authentication. What the chart can do is keep
other pods away from the port, and not float on a mutable image tag. Both are
asserted on the parsed ``helm template`` output: a text scan would pass on a
policy that sits inside a condition which never fires.

A render cannot show enforcement. That needs a cluster whose CNI implements
NetworkPolicy.
"""
from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

REPO = Path(__file__).resolve().parents[2]
CHART = REPO / "deploy" / "helm" / "avaloka"
COMPOSE = REPO / "deploy" / "compose" / "docker-compose.staging.yml"

#: The workloads that build the Chroma client and use it. Adding one here is a
#: decision to let it call an unauthenticated server.
CLIENTS = {"api", "langgraph"}

#: Every optional workload on, so the admitted set is checked against all of
#: them and not only the default ones.
EVERYTHING_ON = tuple(
    arg
    for key in (
        "celery.enabled", "mcp.enabled", "executeService.enabled",
        "modelServer.enabled", "mlflow.enabled", "milvus.enabled",
        "webui.enabled", "ui.enabled", "supabase.enabled", "langgraph.enabled",
        "ops.backfillCeleryResults.enabled",
    )
    for arg in ("--set", f"{key}=true")
) + (
    # Renders the bundled auth stack without credentials; template only.
    "--set", "supabase.requireOwnCredentials=false",
)

#: The server version the chromadb client in the images was tried against.
CHROMA_VERSION = "1.5.9"
PINNED = re.compile(
    rf"^chromadb/chroma:{re.escape(CHROMA_VERSION)}@sha256:[0-9a-f]{{64}}$"
)


def _helm_template(*args: str) -> list[dict]:
    helm = shutil.which("helm")
    if helm is None:
        message = "helm is not installed, so the Chroma NetworkPolicy cannot be checked"
        if os.environ.get("CI") or os.environ.get("AVALOKA_REQUIRE_HELM"):
            pytest.fail(message + "; install helm in this pipeline")
        pytest.skip(message)
    run = subprocess.run(
        [helm, "template", "avaloka", str(CHART), *args],
        capture_output=True, text=True, timeout=180,
    )
    assert run.returncode == 0, f"helm template failed:\n{run.stderr}"
    return [d for d in yaml.safe_load_all(run.stdout) if isinstance(d, dict)]


def _pod_labels(docs: list[dict]) -> dict[str, dict]:
    """'Kind/name' -> pod labels, for everything that creates pods."""
    out = {}
    for doc in docs:
        if doc.get("kind") in {"Deployment", "StatefulSet", "DaemonSet", "Job"}:
            template = doc["spec"]["template"]
        elif doc.get("kind") == "CronJob":
            template = doc["spec"]["jobTemplate"]["spec"]["template"]
        else:
            continue
        out[f"{doc['kind']}/{doc['metadata']['name']}"] = template["metadata"].get("labels") or {}
    return out


def _matches(selector: dict, labels: dict) -> bool:
    for key, value in (selector.get("matchLabels") or {}).items():
        if labels.get(key) != value:
            return False
    for expr in selector.get("matchExpressions") or []:
        key, op, values = expr["key"], expr["operator"], expr.get("values") or []
        if op == "In" and labels.get(key) not in values:
            return False
        if op == "NotIn" and labels.get(key) in values:
            return False
        if op == "Exists" and key not in labels:
            return False
        if op == "DoesNotExist" and key in labels:
            return False
    return True


def _chroma_policies(docs: list[dict]) -> list[dict]:
    """NetworkPolicies in the render that select the Chroma server pod."""
    server = _pod_labels(docs)["StatefulSet/avaloka-chroma"]
    return [
        d for d in docs
        if d.get("kind") == "NetworkPolicy" and _matches(d["spec"]["podSelector"], server)
    ]


def _policy(docs: list[dict]) -> dict:
    policies = _chroma_policies(docs)
    assert len(policies) == 1, (
        f"expected one NetworkPolicy on the Chroma pod, found "
        f"{[p['metadata']['name'] for p in policies]}. Policies are additive, so a "
        "second one can only widen who gets in."
    )
    return policies[0]


def _admitted(policy: dict, labels: dict) -> bool:
    """Whether a same-namespace pod with these labels is let in."""
    return any(
        "podSelector" in peer and _matches(peer["podSelector"], labels)
        for rule in policy["spec"].get("ingress") or []
        for peer in rule.get("from") or []
    )


@pytest.fixture(scope="module")
def default_docs() -> list[dict]:
    return _helm_template()


@pytest.fixture(scope="module")
def full_docs() -> list[dict]:
    return _helm_template(*EVERYTHING_ON)


def test_default_install_fences_the_chroma_pod_and_nothing_else(default_docs):
    policy = _policy(default_docs)
    assert policy["spec"]["policyTypes"] == ["Ingress"]
    selected = [
        name for name, labels in _pod_labels(default_docs).items()
        if _matches(policy["spec"]["podSelector"], labels)
    ]
    assert selected == ["StatefulSet/avaloka-chroma"]


def test_every_rule_names_its_sources_and_only_the_chroma_port(default_docs):
    rules = _policy(default_docs)["spec"]["ingress"]
    assert rules
    for rule in rules:
        # A rule without `from` admits every pod in every namespace.
        assert rule.get("from"), f"rule admits everyone: {rule}"
        assert rule.get("ports") == [{"port": 8000, "protocol": "TCP"}]
        for peer in rule["from"]:
            assert set(peer) == {"podSelector"}, f"unexpected peer by default: {peer}"
            assert peer["podSelector"].get("matchLabels"), f"unscoped peer: {peer}"


def test_only_the_chroma_clients_are_admitted(full_docs):
    policy = _policy(full_docs)
    workloads = _pod_labels(full_docs)
    # The render must actually contain the workloads this is meant to refuse.
    for name in ("Deployment/avaloka-celery", "Deployment/avaloka-celery-redbeat",
                 "Deployment/avaloka-mcp", "Deployment/avaloka-model-server"):
        assert name in workloads, f"{name} missing; rendered {sorted(workloads)}"
    admitted = {
        labels.get("app.kubernetes.io/component")
        for labels in workloads.values() if _admitted(policy, labels)
    }
    assert admitted == CLIENTS


@pytest.mark.parametrize("labels", [
    {},
    {"ray.io/node-type": "head"},
    {"ray.io/node-type": "worker"},
    # The same component name in another release in the namespace.
    {"app.kubernetes.io/name": "avaloka", "app.kubernetes.io/instance": "other",
     "app.kubernetes.io/component": "api"},
    {"app.kubernetes.io/component": "api"},
], ids=["unlabelled", "ray-head", "ray-worker", "other-release", "bare-component"])
def test_pods_the_chart_did_not_create_are_refused(default_docs, labels):
    assert not _admitted(_policy(default_docs), labels)


def test_the_allowed_port_follows_chroma_port():
    rules = _policy(_helm_template("--set", "chroma.port=9999"))["spec"]["ingress"]
    assert [r["ports"] for r in rules] == [[{"port": 9999, "protocol": "TCP"}]]


def test_extra_peers_are_added_without_replacing_the_built_in_ones():
    docs = _helm_template("--set-json", 'chroma.extraIngressFrom=[{"podSelector":{"matchLabels":{"app":"backup"}}}]')
    policy = _policy(docs)
    assert _admitted(policy, {"app": "backup"})
    assert _admitted(policy, _pod_labels(docs)["Deployment/avaloka"])


def test_values_from_an_older_install_still_get_the_policy():
    # `helm upgrade --reuse-values` from a release without the key.
    assert _policy(_helm_template("--set", "chroma.extraIngressFrom=null"))


def test_there_is_no_switch_that_removes_the_policy():
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert "networkPolicy" not in values["chroma"]


def test_no_server_means_no_policy():
    docs = _helm_template("--set", "chroma.enabled=false")
    assert not [d for d in docs if d.get("kind") == "NetworkPolicy"
                and d["metadata"]["name"] == "avaloka-chroma"]


def test_the_chart_pins_the_server_by_version_and_digest(default_docs):
    sts = next(d for d in default_docs if d.get("kind") == "StatefulSet"
               and d["metadata"]["name"] == "avaloka-chroma")
    images = [c["image"] for c in sts["spec"]["template"]["spec"]["containers"]]
    assert len(images) == 1 and PINNED.match(images[0]), images


def test_staging_compose_runs_the_same_pin_on_loopback_only():
    service = yaml.safe_load(COMPOSE.read_text())["services"]["chromadb"]
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert service["image"] == values["chroma"]["image"]
    assert PINNED.match(service["image"]), service["image"]
    assert service["ports"] == ["127.0.0.1:8000:8000"]
