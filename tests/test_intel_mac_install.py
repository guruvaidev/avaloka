"""install.sh on an Intel Mac: use the conda environment, or say how to make it.

pip alone cannot install current Ray or cryptography there, and its error names
a missing version, not a way out. The installer is run with a stand-in Python
that reports another platform; it stops long before installing anything.
"""
from __future__ import annotations

import os
import pathlib
import shutil
import subprocess
import sys

import pytest

ROOT = pathlib.Path(__file__).resolve().parents[1]

pytestmark = pytest.mark.skipif(shutil.which("bash") is None, reason="needs bash")


def _run(tmp_path, platform_tag: str, has_conda_packages: bool):
    shim = tmp_path / "python-shim"
    shim.write_text(
        "#!/usr/bin/env bash\n"
        'case "$2" in\n'
        f'  *platform.system*) echo {platform_tag} ;;\n'
        f'  *"import ray"*) exit {0 if has_conda_packages else 1} ;;\n'
        # Stop the run at the first thing after the platform check.
        '  *) if [[ "$1" == "-m" ]]; then echo "REACHED $2 $3"; exit 7; fi\n'
        f'     exec {sys.executable} "$@" ;;\n'
        "esac\n")
    shim.chmod(0o755)
    env = {k: v for k, v in os.environ.items() if k != "CONDA_PREFIX"}
    env["PYTHON"] = str(shim)
    return subprocess.run(["bash", str(ROOT / "scripts/install.sh"), "--venv", str(tmp_path / "venv")],
                          cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)


def test_an_intel_mac_without_the_environment_is_told_how_to_make_it(tmp_path):
    run = _run(tmp_path, "Darwin-x86_64", has_conda_packages=False)
    out = run.stdout + run.stderr
    assert run.returncode != 0 and "conda env create -f scripts/environment-intel-mac.yml" in out, out
    assert "REACHED" not in out, "it went on to create or install something"


def test_an_intel_mac_in_the_environment_installs_into_it(tmp_path):
    out = _run(tmp_path, "Darwin-x86_64", has_conda_packages=True).stdout
    assert "using the conda environment" in out, out
    assert "REACHED pip install" in out and "REACHED venv" not in out, out


@pytest.mark.parametrize("platform_tag", ["Linux-x86_64", "Linux-aarch64", "Darwin-arm64"])
def test_every_other_platform_makes_a_virtualenv_as_before(tmp_path, platform_tag):
    out = _run(tmp_path, platform_tag, has_conda_packages=False).stdout
    assert "REACHED venv" in out and "Intel Mac" not in out, out
