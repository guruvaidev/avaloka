"""BLOG_API_KEY reaches the web UI only from an operator-made Secret.

Default installs must not carry the variable at all: the UI server then
refuses every blog write (fails closed).
"""

from __future__ import annotations

import os
import pathlib
import shutil
import subprocess

import pytest
import yaml

REPO_ROOT = pathlib.Path(__file__).resolve().parents[2]
CHART_ROOT = REPO_ROOT / "deploy" / "helm" / "avaloka"


def _env(*args: str) -> list[dict]:
    helm = shutil.which("helm")
    if helm is None:
        message = "helm is not installed, so the chart's web UI environment cannot be checked"
        if os.environ.get("CI") or os.environ.get("AVALOKA_REQUIRE_HELM"):
            pytest.fail(message + "; install helm in this pipeline")
        pytest.skip(message)
    result = subprocess.run([helm, "template", "avaloka", str(CHART_ROOT), *args],
                            capture_output=True, text=True, cwd=str(REPO_ROOT))
    assert result.returncode == 0, f"helm template failed:\n{result.stderr}"
    pods = [d for d in yaml.safe_load_all(result.stdout)
            if isinstance(d, dict) and d.get("kind") == "Deployment"
            and d["metadata"]["name"] == "avaloka-webui"]
    assert len(pods) == 1
    return pods[0]["spec"]["template"]["spec"]["containers"][0]["env"]


def _blog(env: list[dict]) -> list[dict]:
    return [e for e in env if e["name"] == "BLOG_API_KEY"]


def test_default_install_has_no_blog_api_key() -> None:
    assert _blog(_env()) == []


def test_named_secret_is_an_optional_secret_key_ref() -> None:
    (entry,) = _blog(_env("--set", "webui.blogApiKey.existingSecret=fake-blog-secret"))
    assert "value" not in entry
    assert entry["valueFrom"]["secretKeyRef"] == {
        "name": "fake-blog-secret", "key": "BLOG_API_KEY", "optional": True}


def test_secret_key_is_configurable() -> None:
    (entry,) = _blog(_env("--set", "webui.blogApiKey.existingSecret=fake-blog-secret",
                          "--set", "webui.blogApiKey.secretKey=fake-key"))
    assert entry["valueFrom"]["secretKeyRef"]["key"] == "fake-key"


def test_values_without_the_blog_key_at_all_still_render(tmp_path: pathlib.Path) -> None:
    """`helm upgrade --reuse-values` from an older release has no webui.blogApiKey.

    Helm's reuse merges nothing from the new defaults, so the key is nil and an
    unguarded read fails with a nil pointer. The variable stays absent.
    """
    values = tmp_path / "old-values.yaml"
    values.write_text("webui:\n  replicas: 1\n")
    helm = shutil.which("helm")
    assert helm, "helm is required"
    # A values file given with --reuse-values-like semantics: render with the
    # chart default for blogApiKey explicitly nulled, as a missing key is.
    env = _env("-f", str(values), "--set", "webui.blogApiKey=null")
    assert _blog(env) == []
