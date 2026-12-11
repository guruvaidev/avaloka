"""Ray jobs run on the Avaloka Ray image, which carries the avaloka package.

Analysis RayJobs ran a stock rayproject/ray image and installed libraries at
job start, so a script that imported avaloka.io could not run.
"""
from __future__ import annotations

import pathlib

import pytest
import yaml

from app.infra import ray_manager

ROOT = pathlib.Path(__file__).resolve().parents[1]
TEMPLATE = (ROOT / "app/infra/rayjob.yaml").read_text()


def _containers(text):
    job = next(d for d in yaml.safe_load_all(text) if d["kind"] == "RayJob")["spec"]
    spec = job["rayClusterSpec"]
    groups = [spec["headGroupSpec"], *spec["workerGroupSpecs"]]
    # The submitter pod too: left to KubeRay it pulls a side-loaded :latest.
    pods = [g["template"] for g in groups] + [job["submitterPodTemplate"]]
    return [p["spec"]["containers"][0] for p in pods]


@pytest.fixture(autouse=True)
def _no_override(monkeypatch):
    monkeypatch.delenv("AVALOKA_RAY_IMAGE", raising=False)
    monkeypatch.delenv("AVALOKA_RAY_IMAGE_PULL_POLICY", raising=False)


@pytest.mark.parametrize("configured,image,policy", [
    ("", "avaloka-ray:latest", "IfNotPresent"),
    ("registry.example/avaloka-ray:2.0.0", "registry.example/avaloka-ray:2.0.0", "Always"),
    ("avaloka-ray:mine", "avaloka-ray:mine", "IfNotPresent"),
])
def test_the_template_runs_the_configured_image(monkeypatch, configured, image, policy):
    monkeypatch.setenv("AVALOKA_RAY_IMAGE", configured)
    found = _containers(ray_manager.apply_ray_image(TEMPLATE))
    assert [(c["image"], c["imagePullPolicy"]) for c in found] == [(image, policy)] * 3


def test_both_renderers_apply_the_override(monkeypatch, tmp_path):
    from app.agents.execution_agent import render_rayjob_yaml
    from app.infra.rayjob_renderer import render_rayjob_yaml_from_file

    monkeypatch.setenv("AVALOKA_RAY_IMAGE", "registry.example/avaloka-ray:2.0.0")
    script = "print('image: avaloka-ray:latest')"
    rendered = render_rayjob_yaml(TEMPLATE, "j", "default", 1, "s3://b/k.csv", script, "s")
    assert {c["image"] for c in _containers(rendered)} == {"registry.example/avaloka-ray:2.0.0"}
    assert script in rendered, "the user's script is not rewritten"

    template = tmp_path / "t.yaml"
    template.write_text("image: avaloka-ray:latest\nname: __RAYJOB_NAME__\n")
    out = render_rayjob_yaml_from_file(
        template_path=str(template), rayjob_name="j", ray_namespace="default",
        data_source_uri="s3://b/k.csv", cloud_secret_name="s")
    assert "image: registry.example/avaloka-ray:2.0.0" in out


def test_the_job_installs_nothing_at_start():
    from app.infra.ray_job_runner import _extract_runtime_env_from_yaml

    assert "pip" not in _extract_runtime_env_from_yaml(TEMPLATE)


def test_user_clusters_follow_the_same_image(monkeypatch):
    from app.infra import user_ray_clusters as urc

    monkeypatch.delenv("RAY_USER_CLUSTER_IMAGE", raising=False)
    assert urc._image() == "avaloka-ray:latest"
    monkeypatch.setenv("AVALOKA_RAY_IMAGE", "registry.example/avaloka-ray:2.0.0")
    assert urc._image() == "registry.example/avaloka-ray:2.0.0"


def test_the_image_installs_the_package_and_its_loaders():
    dockerfile = (ROOT / "deploy/docker/Dockerfile.ray").read_text()
    assert "pip install --no-cache-dir --no-deps /tmp/avaloka-src" in dockerfile
    assert "tesseract-ocr" in dockerfile
    wanted = (ROOT / "deploy/docker/requirements-ray-jobs.txt").read_text()
    for dist in ("pyarrow", "pypdf", "pypdfium2", "Pillow", "pytesseract", "s3fs"):
        assert f"\n{dist}" in wanted, dist
    assert "\nopencv" not in wanted, "FFmpeg is LGPL; only permissive licences ship"


def test_video_without_a_decoder_says_why(monkeypatch, tmp_path):
    from avaloka.io import complex as cx

    monkeypatch.setenv("AVALOKA_VIDEO_UNSUPPORTED", "Video datasets are not supported on this Ray image.")
    monkeypatch.setattr(cx, "_module_available", lambda name: False)
    clip = tmp_path / "clip.mp4"
    clip.write_bytes(b"x")
    with pytest.raises(cx.MissingCapabilityError, match="not supported on this Ray image"):
        cx.load_complex_data(clip)


def test_the_runner_waits_for_kuberay_to_finish_with_the_job(monkeypatch):
    from app.infra import ray_job_runner as rr

    states = [{"jobStatus": "SUCCEEDED", "jobDeploymentStatus": "Running"},
              {"jobStatus": "SUCCEEDED", "jobDeploymentStatus": "Complete"}]
    monkeypatch.setattr(rr, "get_rayjob_json", lambda *a, **k: {"status": states.pop(0)})
    done = rr.wait_for_rayjob("j", poll_interval_s=0)
    assert done["status"]["jobDeploymentStatus"] == "Complete"
