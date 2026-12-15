"""The default install needs no LangGraph server, and so no image for one.

avaloka-langgraph is not publicly pullable, so a chart that runs it by default
cannot be installed by anyone else. The API keeps the thread registry itself
when LANGGRAPH_API_URL is empty (app/api/thread_registry.py).
"""

from __future__ import annotations

import fnmatch
import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART = ROOT / "deploy" / "helm" / "avaloka"


def _render(*args: str) -> list[dict]:
    helm = shutil.which("helm")
    if helm is None:
        if os.environ.get("CI") or os.environ.get("AVALOKA_REQUIRE_HELM"):
            pytest.fail("helm is not installed; install it in this pipeline")
        pytest.skip("helm is not installed")
    run = subprocess.run([helm, "template", "avaloka", str(CHART), *args],
                         capture_output=True, text=True, timeout=180)
    assert run.returncode == 0, run.stderr[-800:]
    return [d for d in yaml.safe_load_all(run.stdout) if isinstance(d, dict)]


def _url(docs: list[dict]) -> str:
    cm = next(d for d in docs if d["kind"] == "ConfigMap" and d["metadata"]["name"] == "avaloka-config")
    return cm["data"]["LANGGRAPH_API_URL"]


def _images(docs: list[dict]) -> list[str]:
    return [c["image"] for d in docs if d["kind"] in ("Deployment", "StatefulSet")
            for c in d["spec"]["template"]["spec"]["containers"]]


def test_default_install_has_no_langgraph_server():
    docs = _render()
    assert not [d["metadata"]["name"] for d in docs if d["metadata"]["name"].endswith("-langgraph")]
    assert not [i for i in _images(docs) if "avaloka-langgraph" in i]
    assert _url(docs) == ""


def test_the_old_stored_default_url_is_treated_as_empty():
    assert _url(_render("--set-string", "config.langgraphApiUrl=http://localhost:2024/")) == ""


def test_the_server_can_still_be_turned_on_or_named():
    docs = _render("--set", "langgraph.enabled=true")
    assert _url(docs) == "http://avaloka-langgraph:2024"
    assert [i for i in _images(docs) if "avaloka-langgraph" in i]
    assert _url(_render("--set-string", "langgraph.externalUrl=http://lg:1")) == "http://lg:1"


@pytest.mark.parametrize("ignore", [".dockerignore", "ui/.dockerignore"])
@pytest.mark.parametrize("name", [".env.bak.pre-docker-switch", "app/infra/.env.bak.1"])
def test_env_backups_stay_out_of_the_build_context(ignore, name):
    patterns = [l.strip() for l in (ROOT / ignore).read_text().splitlines()
                if l.strip() and not l.startswith(("#", "!"))]
    base = name.rsplit("/", 1)[-1]
    hit = any(
        (p.startswith("**/") and fnmatch.fnmatch(base, p[3:]))
        or ("/" not in p and "/" not in name and fnmatch.fnmatch(name, p))
        for p in patterns
    )
    assert hit, f"{ignore} would send {name} to the build"
