"""What install.sh asks pip for on Linux, with and without an NVIDIA GPU.

PyPI's Linux torch and xgboost both bring NVIDIA libraries, and no pip marker
can see a GPU, so the installer decides. The whole script is run with a
stand-in Python that records every pip command and the requirements it was
given; nothing is downloaded or installed.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]
CPU_INDEX = "https://download.pytorch.org/whl/cpu"

pytestmark = pytest.mark.skipif(
    shutil.which("bash") is None or pathlib.Path("/proc/driver/nvidia/version").exists(),
    reason="needs bash, and a host whose own NVIDIA driver cannot be seen")


def _install(tmp_path, *args, machine="x86_64", nvidia=False, torch_fails=False,
             installed="", env_extra=None):
    fake = tmp_path / "bin"
    fake.mkdir(parents=True)
    log, seen = tmp_path / "pip.log", tmp_path / "requirements.seen"
    scripts = {
        "uname": f'case "$1" in -m) echo {machine} ;; *) echo Linux ;; esac\n',
        "python-shim": f'''case "$1 $2" in
  "-c "*platform.system*) echo Linux-{machine} ;;
  "-c "*) exec {sys.executable} "$@" ;;
  "-m pip")
    shift 2
    echo "$*" >> "{log}"
    case "$*" in
      "show --quiet xgboost") [ "{installed}" = xgboost ] ;;
      list*) printf 'numpy==2.0\\n' ;;
      *"--index-url"*) exit {1 if torch_fails else 0} ;;
      *" -r "*) for a in "$@"; do last="$a"; done; cp "$last" "{seen}" ;;
    esac ;;
  # The first thing after the installs: stop there.
  *) exit 7 ;;
esac
''',
    }
    if nvidia:
        scripts["nvidia-smi"] = "exit 0\n"
    for name, body in scripts.items():
        (fake / name).write_text("#!/usr/bin/env bash\n" + body)
        (fake / name).chmod(0o755)
    env = {"PATH": f"{fake}:/usr/bin:/bin", "HOME": str(tmp_path),
           "PYTHON": str(fake / "python-shim"), **(env_extra or {})}
    run = subprocess.run(["bash", str(ROOT / "scripts/install.sh"), "--no-venv", *args],
                         cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    calls = log.read_text().splitlines() if log.exists() else []
    requirements = seen.read_text() if seen.exists() else None
    return run, calls, requirements


def _torch_call(calls):
    return [c for c in calls if "--index-url" in c]


@pytest.mark.parametrize("machine", ["x86_64", "aarch64"])
def test_without_a_gpu_torch_and_xgboost_are_the_cpu_builds(tmp_path, machine):
    run, calls, requirements = _install(tmp_path, machine=machine)
    assert requirements is not None, run.stdout + run.stderr
    (torch_call,) = _torch_call(calls)
    assert f"--no-deps --index-url {CPU_INDEX}" in torch_call and "torchvision" in torch_call
    lines = requirements.splitlines()
    assert "xgboost-cpu>=2.0.0" in lines and "xgboost>=2.0.0" not in lines
    # Nothing else in the file is rewritten.
    original = (ROOT / "requirements.txt").read_text().splitlines()
    assert [(a, b) for a, b in zip(original, lines) if a != b] == [("xgboost>=2.0.0", "xgboost-cpu>=2.0.0")]
    assert len(original) == len(lines)
    assert "no CUDA or NVIDIA packages installed" in run.stdout


@pytest.mark.parametrize("args,nvidia", [((), True), (("--gpu",), False)])
def test_with_a_gpu_or_dash_dash_gpu_nothing_changes(tmp_path, args, nvidia):
    run, calls, requirements = _install(tmp_path, *args, nvidia=nvidia)
    assert requirements == (ROOT / "requirements.txt").read_text(), run.stdout + run.stderr
    assert not _torch_call(calls)
    assert any(c.endswith("-r requirements.txt") for c in calls), calls
    assert not any(c.startswith("uninstall") for c in calls)


def test_the_environment_variable_forces_cpu_on_a_gpu_machine(tmp_path):
    _, calls, requirements = _install(tmp_path, nvidia=True, env_extra={"AVALOKA_ACCELERATOR": "cpu"})
    assert _torch_call(calls) and "xgboost-cpu>=2.0.0" in requirements


def test_an_unknown_accelerator_is_refused_before_anything_is_installed(tmp_path):
    run, calls, _ = _install(tmp_path, env_extra={"AVALOKA_ACCELERATOR": "tpu"})
    assert run.returncode != 0 and "unknown AVALOKA_ACCELERATOR" in run.stderr and not calls


def test_an_unreachable_cpu_index_stops_the_install_instead_of_downloading_cuda(tmp_path):
    run, calls, requirements = _install(tmp_path, torch_fails=True)
    assert run.returncode != 0 and "--gpu" in run.stderr, run.stdout + run.stderr
    assert requirements is None and not any(" -r " in c for c in calls), calls


def test_an_earlier_full_xgboost_is_removed_before_the_cpu_one(tmp_path):
    _, calls, _ = _install(tmp_path, installed="xgboost")
    uninstall = [i for i, c in enumerate(calls) if c == "uninstall --quiet --yes xgboost xgboost-cpu"]
    assert uninstall and uninstall[0] < next(i for i, c in enumerate(calls) if " -r " in c)
