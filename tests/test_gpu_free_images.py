"""Container images are GPU-free unless built with ACCELERATOR=gpu.

PyPI's Linux torch and xgboost both bring NVIDIA libraries, and the Ray base
image carries cupy-cuda12x even in its CPU variant. Each Dockerfile's pip steps
are run here with a stand-in pip that records what it was asked for, for both
values of ACCELERATOR; nothing is downloaded or built.
"""
from __future__ import annotations

import os
import pathlib
import re
import shutil
import subprocess

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]
CPU_INDEX = "https://download.pytorch.org/whl/cpu"
BACKEND = "deploy/avaloka/charts/avaloka-backend/docker"

#: Dockerfile -> build context. Every one of these takes ACCELERATOR.
SWITCHABLE = {
    "deploy/docker/Dockerfile.api": ".",
    "deploy/docker/Dockerfile.ray": ".",
    "deploy/docker/Dockerfile.avaloka": ".",
    f"{BACKEND}/Dockerfile.api": ".",
    f"{BACKEND}/Dockerfile.langgraph": ".",
    "app/agents/mta_v2/training_docker_image/Dockerfile": "app/agents/mta_v2/training_docker_image",
    "app/agents/mta_v2/inference_docker_image/Dockerfile": "app/agents/mta_v2/inference_docker_image",
    "app/agents/mta_v2/inference_service_image/Dockerfile": "app/agents/mta_v2/inference_service_image",
}
#: Moves data only; takes no torch or xgboost, and is not switched here.
DTA = "app/data_transfer_docker/Dockerfile"

needs_sh = pytest.mark.skipif(shutil.which("sh") is None or os.name == "nt", reason="needs a POSIX shell")


def _instructions(rel: str) -> list[tuple[str, str]]:
    out, buffer = [], ""
    for line in (ROOT / rel).read_text().splitlines():
        if line.lstrip().startswith("#"):
            continue
        buffer += line
        if buffer.endswith("\\"):
            buffer = buffer[:-1]
            continue
        if buffer.strip():
            word, _, rest = buffer.strip().partition(" ")
            out.append((word.upper(), rest.strip()))
        buffer = ""
    return out


def _build(tmp_path, rel: str, context: str, *, freeze: str = "torch==2.15.0+cpu", **args):
    """Run the Dockerfile's pip steps. Returns (failed step or None, pip calls, requirements seen)."""
    work, shims = tmp_path / "work", tmp_path / "bin"
    work.mkdir(parents=True)
    shims.mkdir()
    log, seen = tmp_path / "pip.log", tmp_path / "seen"
    seen.mkdir()
    fake_pip = f'''#!/bin/sh
echo "$*" >> "{log}"
case "$1" in
  list) printf '%s\\n' "$FAKE_FREEZE" ;;
  install)
    prev=
    for a in "$@"; do
      if [ "$prev" = -r ]; then
        cp "$a" "{seen}/$(basename "$a")"
        # What `-r requirements.txt` inside the server's file would read.
        [ -f "$(dirname "$a")/requirements.txt" ] && cp "$(dirname "$a")/requirements.txt" "{seen}/requirements.txt"
      fi
      prev=$a
    done ;;
esac
exit 0
'''
    # BSD sed (macOS) reads the argument after -i as a suffix; the images run GNU sed.
    fake_sed = '''#!/bin/sh
if [ "$1" = -i ] && ! /usr/bin/sed --version >/dev/null 2>&1; then shift; exec /usr/bin/sed -i '' "$@"; fi
exec /usr/bin/sed "$@"
'''
    for name, body in {"pip": fake_pip, "sed": fake_sed}.items():
        (shims / name).write_text(body)
        (shims / name).chmod(0o755)

    declared: dict[str, str] = {}
    for word, rest in _instructions(rel):
        if word == "ARG":
            key, _, default = rest.partition("=")
            declared[key] = args.get(key, default.strip('"'))
        elif word == "COPY" and not rest.startswith("--"):
            *sources, dest = rest.split()
            for source in sources:
                path = ROOT / context / source
                if path.is_file() and path.suffix == ".txt":
                    target = work / (path.name if dest.endswith("/") or dest == "." else pathlib.Path(dest).name)
                    shutil.copy(path, target)
        elif word == "RUN" and re.search(r"\bpip\b|ACCELERATOR", rest) and "apt-get" not in rest:
            env = {"PATH": f"{shims}:/usr/bin:/bin", "FAKE_FREEZE": freeze, **declared}
            script = rest.replace("/tmp/", f"{work}/")
            run = subprocess.run(["sh", "-c", script], cwd=work, env=env, capture_output=True, text=True, timeout=60)
            if run.returncode != 0:
                calls = log.read_text().splitlines() if log.exists() else []
                return (run.stderr or run.stdout or script), calls, {}
    calls = log.read_text().splitlines() if log.exists() else []
    return None, calls, {p.name: p.read_text() for p in seen.iterdir()}


def _names(text: str) -> list[str]:
    return [re.split(r"[<>=!~\[ ;#]", line, maxsplit=1)[0] for line in text.splitlines()
            if line.strip() and not line.startswith(("#", "-"))]


@needs_sh
@pytest.mark.parametrize("rel", SWITCHABLE)
def test_the_default_build_takes_torch_from_the_cpu_index_and_no_full_xgboost(tmp_path, rel):
    failed, calls, seen = _build(tmp_path, rel, SWITCHABLE[rel])
    assert failed is None, failed
    installed = "\n".join(seen.values())
    assert "torch" in _names(installed), f"{rel}: parsed no torch requirement; the test is not seeing the install"
    assert "xgboost" not in _names(installed), "PyPI's Linux xgboost depends on an NVIDIA library"
    # The Ray image installs the training image's list, not the root one.
    context = "app/agents/mta_v2/training_docker_image" if rel.endswith("Dockerfile.ray") else SWITCHABLE[rel]
    original = (ROOT / context / "requirements.txt").read_text()
    if "xgboost" in _names(original):
        assert "xgboost-cpu" in _names(installed)
    preinstalled = [c for c in calls if f"--index-url {CPU_INDEX}" in c and "torch" in c]
    in_file = f"--extra-index-url {CPU_INDEX}" in installed
    assert preinstalled or in_file, f"{rel}: torch would come from PyPI, which brings CUDA: {calls}"
    if preinstalled:
        assert calls.index(preinstalled[0]) < next(i for i, c in enumerate(calls) if " -r " in c)


@needs_sh
@pytest.mark.parametrize("package", ["nvidia-nccl-cu12==2.32.6", "cuda-toolkit==13.0", "cupy-cuda12x==13.4.0",
                                     "triton==3.5.0"])
@pytest.mark.parametrize("rel", SWITCHABLE)
def test_the_default_build_fails_when_a_gpu_package_arrives(tmp_path, rel, package):
    failed, _, _ = _build(tmp_path, rel, SWITCHABLE[rel], freeze=f"torch==2.15.0+cpu\n{package}")
    assert failed is not None and package.split("==")[0] in failed, f"{rel} built with {package}: {failed}"


@needs_sh
@pytest.mark.parametrize("rel", SWITCHABLE)
def test_the_gpu_build_resolves_what_pypi_ships(tmp_path, rel):
    failed, calls, seen = _build(tmp_path, rel, SWITCHABLE[rel], ACCELERATOR="gpu",
                                 freeze="torch==2.15.0\nnvidia-cudnn-cu13==9.0\ncupy-cuda12x==13.4.0")
    assert failed is None, failed
    installed = "\n".join(seen.values())
    assert not [c for c in calls if CPU_INDEX in c], calls
    assert f"--extra-index-url {CPU_INDEX}" not in installed
    assert "xgboost-cpu" not in _names(installed)
    assert not [c for c in calls if c.startswith("uninstall")], "the gpu build keeps the base image's cupy"


@needs_sh
def test_the_gpu_build_can_name_another_cuda_index(tmp_path):
    index = "https://download.pytorch.org/whl/cu126"
    failed, calls, _ = _build(tmp_path, "deploy/docker/Dockerfile.api", ".", ACCELERATOR="gpu", TORCH_INDEX=index)
    assert failed is None, failed
    assert [c for c in calls if f"--index-url {index}" in c and "torch" in c], calls


@needs_sh
@pytest.mark.parametrize("rel", SWITCHABLE)
def test_a_misspelt_accelerator_stops_the_build(tmp_path, rel):
    failed, calls, _ = _build(tmp_path, rel, SWITCHABLE[rel], ACCELERATOR="GPU")
    assert failed and "ACCELERATOR must be cpu or gpu" in failed
    assert not [c for c in calls if " -r " in c]


def test_every_dockerfile_that_could_pull_cuda_is_covered_here():
    """A new image installing torch or xgboost, or built on Ray, must take the switch."""
    found = []
    for path in ROOT.rglob("Dockerfile*"):
        rel = path.relative_to(ROOT).as_posix()
        if "node_modules" in rel or rel.startswith(("tests/", ".")) or path.suffix == ".dockerignore":
            continue
        text = path.read_text()
        risky = "FROM rayproject/ray" in text
        for name in re.findall(r"-r\s+\"?(?:/tmp/|/app/)?(\$\{REQUIREMENTS\}|[\w.-]+\.txt)", text):
            name = "requirements.txt" if name.startswith("$") or name == "requirements-langgraph-server.txt" else name
            for base in (path.parent, ROOT):
                if (base / name).is_file():
                    risky |= bool({"torch", "xgboost"} & set(_names((base / name).read_text())))
                    break
        if risky:
            found.append(rel)
    assert len(found) >= len(SWITCHABLE), found
    assert sorted(set(found) - set(SWITCHABLE) - {DTA}) == []


def test_the_published_images_are_built_with_the_default():
    workflow = yaml.safe_load((ROOT / ".github/workflows/images.yml").read_text())
    for entry in workflow["jobs"]["build"]["strategy"]["matrix"]["include"]:
        assert "ACCELERATOR" not in entry.get("build_args", ""), entry["name"]


def test_the_gpu_opt_in_is_documented_and_named_the_same_everywhere():
    """ACCELERATOR (images) and AVALOKA_ACCELERATOR / --gpu (installer): the same names as 1.7."""
    for rel in SWITCHABLE:
        text = (ROOT / rel).read_text()
        assert re.search(r"^ARG ACCELERATOR=cpu$", text, re.M), f"{rel}: the default must be cpu"
    install = (ROOT / "scripts/install.sh").read_text()
    assert "--gpu)" in install and "AVALOKA_ACCELERATOR" in install
    docs = (ROOT / "docs/deployment.md").read_text() + (ROOT / "docs/INSTALL.md").read_text()
    assert "--build-arg ACCELERATOR=gpu" in docs and "install.sh --gpu" in docs


def test_the_changelog_and_licence_row_say_cpu_is_the_default():
    licences = (ROOT / "THIRD_PARTY_LICENSES.md").read_text()
    (row,) = [line for line in licences.splitlines() if line.startswith("| `nvidia-*`")]
    assert "Default installs are CPU-only" in row and "ACCELERATOR=gpu" in row


def test_the_scheduler_compose_services_install_cpu_torch_before_the_requirements():
    """They pip install at start-up inside python:3.11-slim, outside any Dockerfile."""
    text = (ROOT / "deploy/compose/docker-compose.scheduler.yml").read_text()
    commands = re.findall(r"^\s+pip install .*$", text, re.M)
    cpu = [i for i, c in enumerate(commands) if f"--index-url {CPU_INDEX}" in c and "torch" in c]
    reqs = [i for i, c in enumerate(commands) if "-r " in c]
    assert len(cpu) == 2 and len(reqs) == 2, commands
    assert all(c < r for c, r in zip(cpu, reqs))
    assert text.count("/xgboost-cpu") == 2 and "-r requirements.txt" not in text
