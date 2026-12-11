"""Every Ray pin in the repository names the same release.

The app talks to the cluster over Ray Client, which refuses a version mismatch,
and the cluster images, the KubeRay CRs and the image requirement files each
carry their own copy of the version. tests/k8s/test_t1_deploy_logic.py checks a
subset of them, but only where helm and kind are present; this one runs in the
hermetic gate.

The runtime templates matter as much as the images: every analysis RayJob ran
rayproject/ray:2.10.0 from app/infra/rayjob.yaml long after the app moved on,
because nothing compared it with anything (found again on the 1.0.1 live run,
2026-11-29). test_every_ray_reference_* walks the
source tree for every `rayproject/ray:` tag and `rayVersion` field instead of
listing files, so a new template cannot slip past it.
"""
from __future__ import annotations

import os
import pathlib
import re

import pytest
import yaml

ROOT = pathlib.Path(__file__).resolve().parents[1]

REQUIREMENT_FILES = (
    "requirements.txt",
    "app/agents/mta_v2/training_docker_image/requirements.txt",
    "app/agents/mta_v2/inference_service_image/requirements.txt",
    "app/agents/mta_v2/inference_docker_image/requirements.txt",
)
RAY_BASE_IMAGES = (
    "deploy/docker/Dockerfile.ray",
    "app/agents/mta_v2/training_docker_image/Dockerfile",
    "app/data_transfer_docker/Dockerfile",
)


# Not shipped or not current: test fixtures, and engineering write-ups that quote
# historical versions on purpose.
SCAN_SKIP_DIRS = {".git", "node_modules", "__pycache__", "tests", "research", "evaluations",
                  ".venv", "venv", "dist", "build"}
SCAN_SUFFIXES = {".py", ".yaml", ".yml", ".json", ".sh", ".toml", ".txt", ".cfg", ""}
RAY_IMAGE_RE = re.compile(r"rayproject/ray:([A-Za-z0-9._-]+)")
VERSION_LITERAL_RE = re.compile(r"\d+\.\d+\.\d+")
RAY_VERSION_RE = re.compile(r"""["']?rayVersion["']?\s*:\s*["']?([^"'\s,}]+)""")


def _source_files():
    for dirpath, dirnames, filenames in os.walk(ROOT):
        dirnames[:] = [d for d in dirnames if d not in SCAN_SKIP_DIRS and not d.startswith(".venv")]
        for name in filenames:
            path = pathlib.Path(dirpath, name)
            if path.suffix in SCAN_SUFFIXES or name.startswith("Dockerfile"):
                try:
                    yield path.relative_to(ROOT).as_posix(), path.read_text(errors="ignore")
                except OSError:
                    continue


def _read(rel: str) -> str:
    return (ROOT / rel).read_text()


#: Intel Macs take Ray from conda-forge (scripts/environment-intel-mac.yml), which
#: has no build of the app's pin. This is the one platform allowed another version.
INTEL_MAC = 'sys_platform == "darwin" and platform_machine == "x86_64"'
EVERYWHERE_ELSE = 'sys_platform != "darwin" or platform_machine != "x86_64"'


def _app_pin() -> str:
    m = re.search(r"^ray\[[^\]]*\]==([0-9.]+) ; " + re.escape(EVERYWHERE_ELSE) + r"\s*$",
                  _read("requirements.txt"), re.M)
    assert m, "requirements.txt has no exact ray pin for the platforms the clusters run on"
    return m.group(1)


def _intel_mac_pin() -> str:
    pins = re.findall(r"^ray\[[^\]]*\]==([0-9.]+) ; " + re.escape(INTEL_MAC) + r"\s*$",
                      _read("requirements.txt"), re.M)
    assert len(pins) == 1, f"requirements.txt must pin Ray once for Intel Macs: {pins}"
    return pins[0]


def test_the_intel_mac_pin_matches_its_conda_environment_and_installer():
    want = _intel_mac_pin()
    env = yaml.safe_load(_read("scripts/environment-intel-mac.yml"))["dependencies"]
    conda = {d.split("=")[0]: d.split("=", 1)[1] for d in env if str(d).startswith("ray-")}
    assert conda == {"ray-default": want, "ray-air": want, "ray-serve": want}, conda
    assert f'ray.__version__ == "{want}"' in _read("scripts/install.sh")


def test_requirement_files_pin_the_app_ray_version():
    want = _app_pin()
    found = {}
    for rel in REQUIREMENT_FILES:
        # The Intel-Mac line is checked on its own, above; no image runs there.
        pins = re.findall(r"^ray(?:\[[^\]]*\])?==([0-9.]+)(?:\s*|\s;\s" + re.escape(EVERYWHERE_ELSE) + r"\s*)$",
                          _read(rel), re.M)
        assert pins, f"{rel} has no exact ray pin"
        found[rel] = pins
    assert all(p == [want] for p in found.values()), f"ray pins disagree with requirements.txt=={want}: {found}"


def test_cluster_images_and_crs_match_the_app_pin():
    want = _app_pin()
    tags = {}
    for rel in RAY_BASE_IMAGES:
        m = re.search(r"^FROM rayproject/ray:([0-9.]+)-py311\s*$", _read(rel), re.M)
        assert m, f"{rel} does not build FROM a pinned rayproject/ray:<version>-py311"
        tags[rel] = m.group(1)
    rc = next(d for d in yaml.safe_load_all(_read("deploy/helm/ray/raycluster.yaml")) if d and d.get("kind") == "RayCluster")
    rs = next(d for d in yaml.safe_load_all(_read("deploy/helm/ray/rayservice.yaml")) if d and d.get("kind") == "RayService")
    tags["raycluster.yaml rayVersion"] = rc["spec"]["rayVersion"]
    tags["rayservice.yaml rayVersion"] = rs["spec"]["rayClusterConfig"]["rayVersion"]
    assert set(tags.values()) == {want}, f"app pins ray=={want}, cluster side has {tags}"


def test_every_ray_image_reference_names_the_app_version():
    want = _app_pin()
    refs, wrong = [], []
    for rel, text in _source_files():
        for m in RAY_IMAGE_RE.finditer(text):
            tag = m.group(1)
            refs.append(f"{rel}: {tag}")
            if tag != want and not tag.startswith(want + "-"):
                wrong.append(f"{rel}: rayproject/ray:{tag}")
    assert len(refs) >= 6, f"found only {len(refs)} rayproject/ray references; is the walk broken? {refs}"
    assert not wrong, f"app pins ray=={want}; these images run something else: {wrong}"


def test_every_ray_version_field_names_the_app_version():
    want = _app_pin()
    refs, wrong = [], []
    for rel, text in _source_files():
        for m in RAY_VERSION_RE.finditer(text):
            if not VERSION_LITERAL_RE.match(m.group(1)):
                # A computed value ("rayVersion": _ray_version(image) in
                # app/infra/user_ray_clusters.py): its default is pinned by
                # test_user_ray_cluster_defaults_name_the_app_version below.
                continue
            refs.append(f"{rel}: {m.group(1)}")
            if m.group(1) != want:
                wrong.append(f"{rel}: rayVersion {m.group(1)}")
    assert len(refs) >= 5, f"found only {len(refs)} rayVersion fields; is the walk broken? {refs}"
    assert not wrong, f"app pins ray=={want}; these clusters declare another version: {wrong}"


USER_CLUSTERS = "app/infra/user_ray_clusters.py"


def test_user_ray_cluster_defaults_name_the_app_version():
    """Per-user RayClusters are built from a default image and a fallback
    rayVersion in Python, not from a template. Ray Client refuses a version
    mismatch, so both must name the app's Ray (RAY_USER_CLUSTER_IMAGE overrides)."""
    want = _app_pin()
    text = (ROOT / USER_CLUSTERS).read_text()
    image = re.search(r'^DEFAULT_IMAGE = "rayproject/ray:([^"]+)"', text, re.M)
    version = re.search(r'^DEFAULT_RAY_VERSION = "([^"]+)"', text, re.M)
    assert image and version, f"{USER_CLUSTERS} must define DEFAULT_IMAGE and DEFAULT_RAY_VERSION"
    assert image.group(1) == want or image.group(1).startswith(want + "-"), (
        f"{USER_CLUSTERS}: default image runs rayproject/ray:{image.group(1)}, the app pins {want}")
    assert version.group(1) == want, f"{USER_CLUSTERS}: fallback rayVersion {version.group(1)}, the app pins {want}"
    assert re.search(r'or DEFAULT_IMAGE\)', text) and re.search(r'else DEFAULT_RAY_VERSION', text), (
        f"{USER_CLUSTERS}: _image()/_ray_version() must fall back to the two constants")


RUNTIME_ENV_TEMPLATES = ("app/infra/rayjob.yaml", "app/infra/rayjob_data_transfer.yaml")
PIN_RE = re.compile(r"[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*")


def _assert_runtime_pins(where: str, pip: list) -> None:
    unpinned = [p for p in pip if not isinstance(p, str) or not PIN_RE.fullmatch(p)]
    assert not unpinned, f"{where}: runtime_env packages must be pinned exactly, with no extras: {unpinned}"
    names = {p.split("==")[0].lower() for p in pip}
    assert "ray" not in names and not any(n.startswith("getdaft") for n in names), (
        f"{where}: a runtime_env must never install Ray, or getdaft (a shim that pulls an unpinned daft): {sorted(names)}")


@pytest.mark.parametrize("rel", RUNTIME_ENV_TEMPLATES)
def test_rayjob_template_runtime_env_is_pinned(rel):
    """Every package a RayJob template installs at start is pinned, and none can replace Ray."""
    # The templates carry render placeholders (e.g. __SECRET_ENV_REFS__) that are
    # not YAML until rendered, so cut the literal block out of the text.
    lines = _read(rel).splitlines()
    start = next(i for i, l in enumerate(lines) if l.strip() == "runtimeEnvYAML: |") + 1
    indent = len(lines[start]) - len(lines[start].lstrip())
    block = []
    for l in lines[start:]:
        if l.strip() and len(l) - len(l.lstrip()) < indent:
            break
        block.append(l[indent:])
    pip = yaml.safe_load("\n".join(block))["pip"]
    assert pip, f"{rel}: runtimeEnvYAML has no pip list"
    _assert_runtime_pins(rel, pip)


