"""The web UI pod is told where its server-side upstreams are.

The browser holds no MCP address: it names the target "mcp-tool" and the UI
server forwards to its own MCP_TOOL_BASE. Unset, the connections health check
has nowhere to go, so the chart points it at the MCP server the API itself calls.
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


def _webui_env(*args: str) -> dict:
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
    assert len(pods) == 1, "expected the one web UI Deployment"
    return {e["name"]: e.get("value") for e in pods[0]["spec"]["template"]["spec"]["containers"][0]["env"]}


def test_the_ui_checks_the_chart_s_own_mcp_server_by_default() -> None:
    env = _webui_env()
    assert env["MCP_TOOL_BASE_DEFAULT"] == "http://avaloka-mcp:8010"


def test_the_chart_s_default_is_not_in_a_variable_older_ui_images_read() -> None:
    # A UI image from before the server-only list publishes MCP_TOOL_BASE into
    # the page and forwards any path to it; the chart must not fill it by itself.
    assert _webui_env()["MCP_TOOL_BASE"] == ""


def test_the_ui_follows_the_mcp_server_the_api_is_given() -> None:
    env = _webui_env("--set", "config.mcpServerUrl=http://mcp.example.internal:9999")
    assert env["MCP_TOOL_BASE_DEFAULT"] == "http://mcp.example.internal:9999"
    assert env["MCP_TOOL_BASE"] == ""


def test_an_explicit_ui_tool_base_wins() -> None:
    env = _webui_env("--set", "config.mcpServerUrl=http://a.internal:1",
                     "--set", "webui.mcp.toolBase=http://b.internal:2")
    assert env["MCP_TOOL_BASE"] == "http://b.internal:2"


def test_no_mcp_server_means_none_is_named() -> None:
    env = _webui_env("--set", "mcp.enabled=false")
    assert env["MCP_TOOL_BASE"] == "" and env["MCP_TOOL_BASE_DEFAULT"] == ""


def test_no_public_api_address_is_invented() -> None:
    assert _webui_env()["PUBLIC_API_BASE"] == ""


def test_the_declared_public_api_address_reaches_the_ui() -> None:
    env = _webui_env("--set", "webui.publicApiBase=https://api.example.test")
    assert env["PUBLIC_API_BASE"] == "https://api.example.test"


def test_the_quickstart_names_the_api_port_it_publishes() -> None:
    services = yaml.safe_load((REPO_ROOT / "docker-compose.quickstart.yml").read_text())["services"]
    port = "${AVALOKA_API_PORT:-9000}"
    assert f"127.0.0.1:{port}:9000" in services["api"]["ports"]
    assert services["ui"]["environment"]["PUBLIC_API_BASE"] == f"http://127.0.0.1:{port}"
