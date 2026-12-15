"""A stalled install of the server venv fails fast and says so.

The script runs with stand-ins for uv and the venv's Python, so nothing is
installed and no test suite starts.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import time

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or shutil.which("timeout") is None,
    reason="needs bash and timeout")


def _stub(path: pathlib.Path, body: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("#!/usr/bin/env bash\n" + body + "\n")
    path.chmod(0o755)


def _run(tmp_path, uv_body: str):
    venv = tmp_path / "venv"
    # Answers the version probe, and stands in for the final pytest run.
    _stub(venv / "bin/python", 'echo "stub-python $1"')
    _stub(tmp_path / "bin/uv", uv_body)
    env = dict(os.environ, LANGGRAPH_SERVER_VENV=str(venv), LANGGRAPH_SERVER_INSTALL_TIMEOUT="2",
               PYTHON=str(venv / "bin/python"), PATH=f"{tmp_path / 'bin'}{os.pathsep}{os.environ['PATH']}")
    started = time.monotonic()
    run = subprocess.run(["bash", str(ROOT / "scripts/langgraph_server_tests.sh")], cwd=ROOT, env=env,
                         capture_output=True, text=True, timeout=90)
    return run, time.monotonic() - started


def test_a_stalled_install_stops_at_the_limit_and_says_why(tmp_path):
    run, took = _run(tmp_path, "echo resolving; sleep 60")
    out = run.stdout + run.stderr
    assert run.returncode in (124, 137) and took < 30, (run.returncode, took, out)
    assert "installing requirements-langgraph-server.txt" in out and "resolving" in out, out
    assert "passed the 2s limit" in out, out


def test_a_failed_install_does_not_go_on_to_the_tests(tmp_path):
    run, _ = _run(tmp_path, "exit 3")
    assert run.returncode == 3 and "-m" not in run.stdout.split("stub-python")[-1], run.stdout + run.stderr


def test_a_good_install_goes_on_to_the_tests(tmp_path):
    run, _ = _run(tmp_path, "echo installed")
    assert run.returncode == 0 and "stub-python -m" in run.stdout, run.stdout + run.stderr
