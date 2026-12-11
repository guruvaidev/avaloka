"""Third-party usage beacons are never attempted once our code has loaded.

``app/core/thirdparty_optout.py`` says what each library sends and which switch
stops it. Each case here runs in a fresh interpreter with the switches stripped
from its environment and a recorder that refuses every non-loopback lookup or
connection (nothing reaches the network) and reports what was tried. Each group
has a control without the switch that must show the call, or the recorder is
not seeing what it is meant to and the other cases would pass vacuously.
"""

from __future__ import annotations

import importlib.util
import json
import os
import socket
import subprocess
import sys
import textwrap
import threading
from pathlib import Path

import pytest

from app.core.thirdparty_optout import (
    RAY_REPORT_URL_VAR,
    THIRDPARTY_TELEMETRY_OPTOUT_ENV,
    disable_thirdparty_telemetry,
)

REPO_ROOT = Path(__file__).resolve().parents[1]

#: mlflow switches its own telemetry off when it sees CI or pytest, which would
#: leave the control with nothing to show on a build machine.
_CI_MARKERS = (
    "PYTEST_CURRENT_TEST", "CI", "GITHUB_ACTIONS", "BITBUCKET_BUILD_NUMBER", "GITLAB_CI",
    "JENKINS_URL", "BUILDKITE", "TF_BUILD", "CIRCLECI", "TRAVIS", "CODEBUILD_BUILD_ARN",
    "TEAMCITY_VERSION", "CLOUD_RUN_EXECUTION", "RUNBOT_HOST_URL", "RUNBOT_BUILD_NAME",
    "RUNBOT_WORKER_ID",
)
_STRIPPED = {*THIRDPARTY_TELEMETRY_OPTOUT_ENV, *_CI_MARKERS, "DAFT_ANALYTICS_ENABLED",
             "HF_HUB_OFFLINE", "AVALOKA_ENV_FILE"}

_RECORDER = textwrap.dedent(
    """
    import json, socket, sys, threading, time

    tried = []

    def _local(host):
        return host in (None, "", "localhost", "::1", "0.0.0.0") or str(host).startswith("127.")

    def _refuse(host):
        tried.append(str(host))
        raise OSError("network disabled by test")

    _gai = socket.getaddrinfo
    socket.getaddrinfo = lambda h, *a, **k: _gai(h, *a, **k) if _local(h) else _refuse(h)
    _connect = socket.socket.connect
    def connect(self, address):
        if self.family in (socket.AF_INET, socket.AF_INET6) and not _local(address[0]):
            _refuse(address[0])
        return _connect(self, address)
    socket.socket.connect = connect

    wait = float(sys.argv[2])  # read first: a CLI case rewrites argv
    exec(compile(sys.argv[1], "<case>", "exec"))

    time.sleep(wait)
    for t in threading.enumerate():
        if t is not threading.current_thread() and t.daemon:
            t.join(timeout=5)
    print("TRIED=" + json.dumps(tried), flush=True)
    import os; os._exit(0)
    """
)


def _clean_env(tmp: Path, **extra: str) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in _STRIPPED}
    env.update(PYTHONPATH=str(REPO_ROOT), HOME=str(tmp), AVALOKA_ENV_FILE=str(tmp / "no.env"),
               MLFLOW_DISABLE_AGENT_HINT="1")
    env.update(extra)
    return env


def _tried(tmp: Path, case: str, wait: float = 1.0, **env: str) -> list:
    proc = subprocess.run(
        [sys.executable, "-c", _RECORDER, case, str(wait)],
        cwd=str(tmp), env=_clean_env(tmp, **env), capture_output=True, text=True, timeout=240,
    )
    assert proc.returncode == 0, proc.stderr[-3000:]
    line = next(ln for ln in proc.stdout.splitlines() if ln.startswith("TRIED="))
    return json.loads(line[len("TRIED="):])


def _need(module: str) -> None:
    if importlib.util.find_spec(module) is None:
        pytest.skip(f"{module} is not installed")


# --------------------------------------------------------------------------- daft

BEACON_HOSTS = ("daft.gateway.scarf.sh", "osstelemetry.io")
DAFT_QUERY = ("import daft\n"
              "daft.from_pydict({'a': [1, 2]}).where(daft.col('a') > 1).collect()\n")


def _beacons(hosts: list) -> list:
    return [h for h in hosts if any(b in h for b in BEACON_HOSTS)]


def test_control_bare_daft_import_and_query_attempt_the_beacon(tmp_path):
    _need("daft")
    import daft

    if daft.get_build_type() == "dev":
        pytest.skip("a dev build of daft sends no beacon")
    assert _beacons(_tried(tmp_path, DAFT_QUERY, wait=3))


@pytest.mark.parametrize("first", [
    "import app\n",
    "import avaloka\n",
    # A DTA module that imports daft at module level.
    "import app.agents.data_transfer_agent.datasink.sql_sink\n",
    # The sampling agent's lazy daft.
    "import app.agents.sampling_agent_daft as s\ns.daft.from_pydict({'a': [1]})\n",
])
def test_no_daft_beacon_once_our_code_has_loaded(tmp_path, first):
    _need("daft")
    tried = _tried(tmp_path, first + DAFT_QUERY, wait=3)
    assert not _beacons(tried), tried


def test_no_daft_beacon_from_a_model_written_script(tmp_path):
    """Generated scripts get a scrubbed environment and import no ``app``."""
    _need("daft")
    from app.executor.env import scrubbed_env

    env = scrubbed_env(source={"PATH": os.environ["PATH"]})
    tried = _tried(tmp_path, DAFT_QUERY, wait=3,
                   **{k: v for k, v in env.items() if k in THIRDPARTY_TELEMETRY_OPTOUT_ENV})
    assert not _beacons(tried), tried
    assert env["DO_NOT_TRACK"] == "true" and env["SCARF_NO_ANALYTICS"] == "true"


# --------------------------------------------------------------------------- mlflow, HF hub

MLFLOW_RUN = ("import mlflow\n"
              "mlflow.set_tracking_uri('sqlite:///m.db')\n"
              "mlflow.set_experiment('optout')\n"
              "with mlflow.start_run():\n"
              "    mlflow.log_param('a', 1)\n")
HF_PING = ("from huggingface_hub.utils import send_telemetry\n"
           "send_telemetry('avaloka-test')\n")


@pytest.mark.parametrize("module, case, host", [
    ("mlflow", MLFLOW_RUN, "mlflow-telemetry.io"),
    ("huggingface_hub", HF_PING, "huggingface.co"),
])
def test_mlflow_and_hf_hub_telemetry_is_off_after_import_app(tmp_path, module, case, host):
    _need(module)
    control = _tried(tmp_path, case, wait=8)
    assert any(host in h for h in control), f"control saw nothing from {module}: {control}"
    for first in ("import app\n", "import avaloka\n"):
        tried = _tried(tmp_path, first + case, wait=8)
        assert not any(host in h for h in tried), tried


# --------------------------------------------------------------------------- langgraph, kedro, dvc

VERSION_CHECK = ("from langgraph_api.cli import _check_newer_version\n"
                 "_check_newer_version('langgraph-api', '0.0.1')\n")
#: A small command wrapped in the CLI's ``@log_command``, as ``dev`` is.
CLI_COMMAND = ("from langgraph_cli.cli import cli\n"
               "cli(['dockerfile', 'Dockerfile.out', '-c', 'langgraph.json'], standalone_mode=False)\n")
KEDRO_INFO = ("from kedro.framework.cli.cli import main\n"
              "import sys; sys.argv = ['kedro', 'info']\n"
              "try:\n    main()\nexcept SystemExit:\n    pass\n")


def _switches() -> dict:
    """What the images, compose and chart put in a process's environment."""
    return dict(THIRDPARTY_TELEMETRY_OPTOUT_ENV)


@pytest.mark.parametrize("module, case, host", [
    ("langgraph_api", VERSION_CHECK, "pypi.org"),
    ("langgraph_cli", CLI_COMMAND, "supabase.co"),
    ("kedro_telemetry", KEDRO_INFO, "heapanalytics.com"),
])
def test_switches_in_the_environment_stop_the_clis(tmp_path, module, case, host):
    """These run before any app module, so only the environment can stop them."""
    _need(module)
    (tmp_path / "g.py").write_text("graph = None\n")
    (tmp_path / "langgraph.json").write_text('{"dependencies": ["."], "graphs": {"g": "./g.py:graph"}}')
    control = _tried(tmp_path, case, wait=3)
    assert any(host in h for h in control), f"control saw nothing from {module}: {control}"
    tried = _tried(tmp_path, case, wait=3, **_switches())
    assert not any(host in h for h in tried), tried


# --------------------------------------------------------------------------- Ray

RAY_CHECK = ("from ray._common.usage import usage_lib as u\n"
             "print('R=%s %s' % (u.usage_stats_enabled(), u._usage_stats_report_url()))\n")


def test_ray_reports_are_off_and_its_disabled_record_stays_local(tmp_path):
    """A ``ray start`` head posts a record even with reports off, so the URL moves too."""
    _need("ray")

    def check(first: str, **env: str) -> str:
        proc = subprocess.run([sys.executable, "-c", first + RAY_CHECK], cwd=str(tmp_path),
                              env=_clean_env(tmp_path, **env), capture_output=True, text=True, timeout=120)
        assert proc.returncode == 0, proc.stderr[-2000:]
        return proc.stdout.strip().splitlines()[-1]

    assert check("") == "R=True https://usage-stats.ray.io/"
    assert check("import app\n") == "R=False http://127.0.0.1:9/"
    # Turning the reports on keeps Ray's own URL.
    assert check("import app\n", RAY_USAGE_STATS_ENABLED="1") == "R=True https://usage-stats.ray.io/"


# --------------------------------------------------------------------------- onnxruntime
#
# The 1DS uploader is native code (CFNetwork on macOS, libcurl elsewhere), so
# the Python recorder cannot see it. What can be seen: with telemetry on, ORT
# creates a persistent device identifier and an event queue under HOME; its
# Privacy.md says ORT_DISABLE_TELEMETRY=1 creates neither. The control must not
# send anything either: its HTTP goes to a proxy that refuses, and on macOS,
# where CFNetwork ignores that proxy, sandbox-exec denies the network.

ORT_SESSION = textwrap.dedent(
    """
    import time
    import numpy as np
    import onnxruntime as ort
    from onnx import TensorProto, helper
    v = lambda n: helper.make_tensor_value_info(n, TensorProto.FLOAT, [1])
    g = helper.make_graph([helper.make_node("Identity", ["x"], ["y"])], "g", [v("x")], [v("y")])
    m = helper.make_model(g, opset_imports=[helper.make_opsetid("", 13)])
    m.ir_version = 8
    s = ort.InferenceSession(m.SerializeToString(), providers=["CPUExecutionProvider"])
    s.run(None, {"x": np.ones(1, dtype=np.float32)})
    time.sleep(3)
    """
)
_SANDBOX = ('(version 1)(allow default)(deny network-outbound (remote ip))'
            '(allow network-outbound (remote ip "localhost:*"))')


def _ort_traces(tmp: Path, case: str) -> list:
    tmp.mkdir()
    with socket.socket() as srv:
        srv.bind(("127.0.0.1", 0))
        srv.listen(16)

        def refuse():
            while True:
                try:
                    conn, _ = srv.accept()
                    conn.sendall(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\n\r\n")
                    conn.close()
                except OSError:
                    return

        threading.Thread(target=refuse, daemon=True).start()
        proxy = f"http://127.0.0.1:{srv.getsockname()[1]}"
        env = _clean_env(tmp, HTTPS_PROXY=proxy, https_proxy=proxy, HTTP_PROXY=proxy,
                         http_proxy=proxy, ALL_PROXY=proxy)
        env.pop("NO_PROXY", None)
        env.pop("no_proxy", None)
        command = [sys.executable, "-c", case]
        if sys.platform == "darwin":
            command = ["/usr/bin/sandbox-exec", "-p", _SANDBOX, *command]
        proc = subprocess.run(command, cwd=str(tmp), env=env, capture_output=True, text=True, timeout=240)
    assert proc.returncode == 0, proc.stderr[-2000:]
    return sorted(p.name for p in tmp.rglob("*") if p.name in ("deviceid", "onnxruntime.db"))


def test_onnxruntime_creates_no_telemetry_identifier_or_queue(tmp_path):
    _need("onnxruntime")
    _need("onnx")
    if sys.platform == "darwin" and not os.path.exists("/usr/bin/sandbox-exec"):
        pytest.skip("no sandbox-exec: the control could reach the network")
    if not _ort_traces(tmp_path / "bare", ORT_SESSION):
        pytest.skip("this onnxruntime build leaves no telemetry state to control against")
    assert _ort_traces(tmp_path / "app", "import app\n" + ORT_SESSION) == []


# --------------------------------------------------------------------------- defaults, not overrides

def _isolate(monkeypatch, tmp_path):
    for name in THIRDPARTY_TELEMETRY_OPTOUT_ENV:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("AVALOKA_ENV_FILE", str(tmp_path / "test.env"))


def test_opt_out_is_a_default_not_an_override(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    assert disable_thirdparty_telemetry() == THIRDPARTY_TELEMETRY_OPTOUT_ENV
    monkeypatch.setenv("DO_NOT_TRACK", "false")
    assert disable_thirdparty_telemetry()["DO_NOT_TRACK"] == "false"


def test_a_line_in_dot_env_wins(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    (tmp_path / "test.env").write_text("MLFLOW_DISABLE_TELEMETRY=false\nOTHER=1\n")
    env = disable_thirdparty_telemetry()
    assert env["MLFLOW_DISABLE_TELEMETRY"] == "false"
    assert env["SCARF_NO_ANALYTICS"] == "true" and "OTHER" not in env


def test_turning_ray_reports_on_leaves_its_url_alone(monkeypatch, tmp_path):
    _isolate(monkeypatch, tmp_path)
    monkeypatch.setenv("RAY_USAGE_STATS_ENABLED", "1")
    assert RAY_REPORT_URL_VAR not in disable_thirdparty_telemetry()
    assert RAY_REPORT_URL_VAR not in os.environ


def test_the_cli_package_carries_the_same_switches():
    from avaloka import thirdparty_optout as cli

    assert cli.THIRDPARTY_TELEMETRY_OPTOUT_ENV == THIRDPARTY_TELEMETRY_OPTOUT_ENV

    def code(path: str) -> str:
        text = (REPO_ROOT / path).read_text("utf-8")
        return text[text.index("from __future__"):].replace("parents[1]", "parents[2]")

    assert code("avaloka/thirdparty_optout.py") == code("app/core/thirdparty_optout.py")


def test_env_example_does_not_turn_langsmith_tracing_on():
    """The LangGraph server traces for any non-empty key, placeholder or not."""
    from dotenv import dotenv_values

    values = dotenv_values(REPO_ROOT / ".env.example")
    assert values.get("LANGSMITH_API_KEY") == ""
    assert "LANGSMITH_TRACING" not in values
