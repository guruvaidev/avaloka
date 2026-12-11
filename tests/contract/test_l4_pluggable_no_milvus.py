"""Milvus and pymilvus are gone; Layer 4 episodic memory is a pluggable backend.

pymilvus shipped as an optional, off-by-default dependency and is removed. These
checks keep it removed, over everything that can bring it back:

  * tracked Python, requirement files, Dockerfiles, compose files and the chart
    name neither the package nor a Milvus service, image or chart template;
  * the chart renders no Milvus workload, and an older values file that still
    sets `milvus.enabled: true` renders (the key is ignored, not an error) and
    is told so in NOTES.txt;
  * the application selects the backend with MEMORY_L4_BACKEND, default "none".
"""

from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
CHART = REPO / "deploy" / "helm" / "avaloka"

# The one place that names the old settings: it tells an operator they are ignored.
WARNING_SITE = "app/services/db/episodic_backend.py"
CHART_NOTE_FILES = {"deploy/helm/avaloka/templates/NOTES.txt", "deploy/helm/avaloka/values.yaml"}


def _tracked() -> list[str]:
    out = subprocess.run(["git", "ls-files"], cwd=REPO, capture_output=True, text=True, check=True)
    return [p for p in out.stdout.splitlines() if (REPO / p).is_file()]


def _read(rel: str) -> str:
    return (REPO / rel).read_text("utf-8", errors="ignore")


def _is_dependency_file(rel: str) -> bool:
    name = pathlib.PurePosixPath(rel).name
    return (name.startswith("requirements") and name.endswith(".txt")) or name in {
        "pyproject.toml", "setup.py", "setup.cfg", "Pipfile", "constraints.txt"
    } or name.startswith("Dockerfile")


def _is_compose(rel: str) -> bool:
    name = pathlib.PurePosixPath(rel).name
    return name.startswith(("docker-compose", "compose")) and name.endswith((".yml", ".yaml"))


def test_pymilvus_is_named_nowhere_that_installs_or_imports_it():
    offenders = []
    for rel in _tracked():
        if rel.startswith(("docs/", "tests/")) or rel == "CHANGELOG.md":
            continue  # history and this guard's own wording
        if rel.endswith((".py", ".txt", ".toml", ".cfg", ".yml", ".yaml", ".tpl", ".sh")) \
                or _is_dependency_file(rel):
            if re.search(r"pymilvus", _read(rel), re.I):
                offenders.append(rel)
    assert not offenders, f"pymilvus is back in: {offenders}"


def test_no_python_module_imports_a_milvus_client():
    offenders = []
    for rel in _tracked():
        if rel.endswith(".py") and not rel.startswith("tests/"):
            if re.search(r"^\s*(from|import)\s+[\w.]*milvus", _read(rel), re.M | re.I):
                offenders.append(rel)
    assert not offenders, offenders
    assert not (REPO / "app/services/db/milvus_client.py").exists()
    assert not (REPO / "app/services/milvus_recorder.py").exists()


def test_no_dockerfile_requirement_file_or_compose_service_runs_milvus():
    offenders = []
    for rel in _tracked():
        if _is_compose(rel):
            services = (yaml.safe_load(_read(rel)) or {}).get("services") or {}
            for name, spec in services.items():
                blob = f"{name} {(spec or {}).get('image', '')} {(spec or {}).get('container_name', '')}"
                if re.search(r"milvus|attu|zilliz", blob, re.I):
                    offenders.append(f"{rel}: service {name}")
        elif _is_dependency_file(rel) and re.search(r"milvus|zilliz", _read(rel), re.I):
            offenders.append(rel)
    assert not offenders, offenders
    assert not (REPO / "docker-compose.yml").exists(), "the root compose file was the Milvus stack"


def test_the_chart_carries_no_milvus_template_values_key_or_image():
    assert not list((CHART / "templates").glob("*milvus*"))
    values = yaml.safe_load((CHART / "values.yaml").read_text())
    assert "milvus" not in values
    assert values["memory"]["l4Backend"] == "none"
    offenders = []
    for path in sorted((CHART / "templates").iterdir()):
        rel = str(path.relative_to(REPO))
        if rel in CHART_NOTE_FILES:
            continue
        if re.search(r"milvus|zilliz|etcd", path.read_text("utf-8", errors="ignore"), re.I):
            offenders.append(rel)
    assert not offenders, offenders
    assert not (REPO / "app/infra/manifests/helm-values/milvus-values.yaml").exists()


def test_the_data_stack_installer_no_longer_offers_milvus():
    from app.infra.deploy_stack import DATA_STACK
    assert "milvus" not in DATA_STACK


# ── the chart, rendered ──────────────────────────────────────────────────────


def _helm() -> str:
    helm = shutil.which("helm")
    if helm is None:
        message = "helm is not installed, so the rendered chart cannot be checked"
        if os.environ.get("CI") or os.environ.get("AVALOKA_REQUIRE_HELM"):
            pytest.fail(message + "; install helm in this pipeline")
        pytest.skip(message)
    return helm


def _render(*args: str) -> list[dict]:
    result = subprocess.run([_helm(), "template", "avaloka", str(CHART), *args],
                            capture_output=True, text=True, cwd=str(REPO), timeout=180)
    assert result.returncode == 0, f"helm template failed:\n{result.stderr[-800:]}"
    return [d for d in yaml.safe_load_all(result.stdout) if isinstance(d, dict)]


def _app_config(docs: list[dict]) -> dict:
    maps = [d for d in docs if d.get("kind") == "ConfigMap" and d["metadata"]["name"] == "avaloka-config"]
    assert len(maps) == 1
    return maps[0]["data"]


def test_the_default_render_selects_no_layer_4_backend_and_has_no_milvus_setting():
    docs = _render()
    data = _app_config(docs)
    assert data["MEMORY_L4_BACKEND"] == "none"
    assert not [k for k in data if k.startswith("MILVUS_")]
    assert not [d["metadata"]["name"] for d in docs if "milvus" in d["metadata"]["name"]]


def test_an_older_values_file_that_enables_milvus_still_renders_and_changes_nothing(tmp_path):
    old = tmp_path / "old-values.yaml"
    old.write_text(
        "milvus:\n  enabled: true\n  host: milvus.internal\n  port: 19530\n"
        "  image: milvusdb/milvus:v2.5.4\n  etcdImage: quay.io/coreos/etcd:v3.5.16\n"
        "  persistence: {enabled: true, size: 10Gi}\n"
    )
    docs = _render("-f", str(old))
    data = _app_config(docs)
    assert not [k for k in data if k.startswith("MILVUS_")]
    assert data["MEMORY_L4_BACKEND"] == "none"
    assert "milvus" not in yaml.safe_dump(docs).lower()
    assert [d["kind"] for d in docs] == [d["kind"] for d in _render()], "the old key changed the render"


def test_an_older_values_file_is_told_the_setting_is_ignored(tmp_path):
    old = tmp_path / "old-values.yaml"
    old.write_text("milvus:\n  enabled: true\n")
    result = subprocess.run([_helm(), "install", "avaloka", str(CHART), "--dry-run=client", "-f", str(old)],
                            capture_output=True, text=True, cwd=str(REPO), timeout=180)
    assert result.returncode == 0, result.stderr[-800:]
    assert "WARNING: milvus.enabled is ignored" in result.stdout
    clean = subprocess.run([_helm(), "install", "avaloka", str(CHART), "--dry-run=client"],
                           capture_output=True, text=True, cwd=str(REPO), timeout=180)
    assert "milvus.enabled is ignored" not in clean.stdout
