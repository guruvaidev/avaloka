"""The web UI pod is told where its server-side upstreams are.

The browser holds no MCP address: it names a target and the UI server forwards
to its own setting. The default for the tool server travels in
MCP_TOOL_BASE_DEFAULT, which UI images from before this chart do not read: they
would publish MCP_TOOL_BASE into the page and forward any path to it.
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
OLD_VALUES = REPO_ROOT / "tests" / "fixtures" / "helm" / "values-2026-09-12.yaml"


def _webui_env(*args: str, chart: pathlib.Path = CHART_ROOT) -> dict:
    helm = shutil.which("helm")
    if helm is None:
        message = "helm is not installed, so the chart's web UI environment cannot be checked"
        if os.environ.get("CI") or os.environ.get("AVALOKA_REQUIRE_HELM"):
            pytest.fail(message + "; install helm in this pipeline")
        pytest.skip(message)
    result = subprocess.run([helm, "template", "avaloka", str(chart), *args],
                            capture_output=True, text=True, cwd=str(REPO_ROOT))
    assert result.returncode == 0, f"helm template failed:\n{result.stderr}"
    pods = [d for d in yaml.safe_load_all(result.stdout)
            if isinstance(d, dict) and d.get("kind") == "Deployment"
            and d["metadata"]["name"] == "avaloka-webui"]
    assert len(pods) == 1, "expected the one web UI Deployment"
    return {e["name"]: e.get("value") for e in pods[0]["spec"]["template"]["spec"]["containers"][0]["env"]}


def test_the_ui_checks_the_chart_s_own_mcp_server_by_default() -> None:
    env = _webui_env()
    assert env["MCP_TOOL_BASE_DEFAULT"] == "http://avaloka-mcp:8010"
    assert env["MCP_TOOL_BASE"] == ""


def test_the_default_follows_the_mcp_server_the_api_is_given() -> None:
    env = _webui_env("--set", "config.mcpServerUrl=http://mcp.example.internal:9999")
    assert env["MCP_TOOL_BASE_DEFAULT"] == "http://mcp.example.internal:9999"


def test_an_explicit_ui_tool_base_is_passed_through() -> None:
    env = _webui_env("--set", "webui.mcp.toolBase=http://b.internal:2")
    assert env["MCP_TOOL_BASE"] == "http://b.internal:2"


def test_no_mcp_server_means_none_is_named() -> None:
    env = _webui_env("--set", "mcp.enabled=false")
    assert env["MCP_TOOL_BASE"] == "" and env["MCP_TOOL_BASE_DEFAULT"] == ""


def test_database_registration_stays_off_unless_asked_for() -> None:
    """/customers/register takes no sign-in, so no default opens it."""
    assert _webui_env()["MCP_API_BASE"] == ""
    env = _webui_env("--set", "webui.mcp.apiBase=http://avaloka-mcp:8010")
    assert env["MCP_API_BASE"] == "http://avaloka-mcp:8010"


def test_no_public_api_address_is_invented() -> None:
    assert _webui_env()["PUBLIC_API_BASE"] == ""


def test_the_declared_public_api_address_reaches_the_ui() -> None:
    env = _webui_env("--set", "webui.publicApiBase=https://api.example.test")
    assert env["PUBLIC_API_BASE"] == "https://api.example.test"


def test_reuse_values_renders_without_the_new_setting(tmp_path: pathlib.Path) -> None:
    """`helm upgrade --reuse-values`: the old values, the new templates."""
    chart = tmp_path / "avaloka"
    shutil.copytree(CHART_ROOT, chart)
    shutil.copyfile(OLD_VALUES, chart / "values.yaml")
    env = _webui_env(chart=chart)
    assert env["PUBLIC_API_BASE"] == ""
    assert env["MCP_TOOL_BASE"] == ""
    assert env["MCP_TOOL_BASE_DEFAULT"] in ("", "http://avaloka-mcp:8010")
