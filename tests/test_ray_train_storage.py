"""Ray Train checkpoint storage for the training job (ray_storage.py).

Live finding, KubeRay 1.4.2 on kind, 2026-11-28: the job had a GCS branch and
fell back to /tmp/ray-results on the chart's SeaweedFS store; with head and
worker on different pods the first train.report() failed with "Unable to set
up cluster storage". Every rule below is what the job now does instead.
"""
from __future__ import annotations

import importlib.util
import pathlib
from types import SimpleNamespace

import pytest

_PATH = pathlib.Path(__file__).resolve().parents[1] / "app/agents/mta_v2/training_docker_image/ray_storage.py"
spec = importlib.util.spec_from_file_location("ray_storage", _PATH)
ray_storage = importlib.util.module_from_spec(spec); spec.loader.exec_module(ray_storage)  # type: ignore[union-attr]


class _FS:
    """Stands in for pyarrow.fs: records the constructor arguments."""
    def __init__(self):
        self.calls = []
    def S3FileSystem(self, **kw):
        self.calls.append(("s3", kw)); return SimpleNamespace(kind="s3", **kw)
    def GcsFileSystem(self, **kw):
        self.calls.append(("gcs", kw)); return SimpleNamespace(kind="gcs")


CHART_ENV = {  # what avaloka-config + the object-store Secret put in a Ray pod
    "STORAGE_BACKEND": "s3", "S3_ENDPOINT_URL": "http://avaloka-seaweedfs:8333", "S3_BUCKET": "avaloka",
    "AWS_ACCESS_KEY_ID": "ak", "AWS_SECRET_ACCESS_KEY": "sk",
    "DATA_SOURCE_URI": "s3://avaloka/ed264eb6.csv", "MLFLOW_DEFAULT_ARTIFACT_ROOT": "",
}


def test_chart_s3_store_gives_a_shared_bucket_path_through_the_endpoint():
    fs = _FS()
    path, filesystem, rule = ray_storage.resolve_train_storage(CHART_ENV, fs_module=fs)
    assert path == "avaloka/ray-results" and filesystem.kind == "s3", (path, rule)
    (_, kw), = fs.calls
    assert kw == {"region": "us-east-1", "access_key": "ak", "secret_key": "sk",
                  "endpoint_override": "avaloka-seaweedfs:8333", "scheme": "http"}, kw
    assert "DATA_SOURCE_URI" in rule


def test_s3_artifact_root_wins_over_the_dataset_bucket_and_drops_the_file_name():
    fs = _FS()
    env = {**CHART_ENV, "MLFLOW_DEFAULT_ARTIFACT_ROOT": "s3://artifacts/mlflow/root.json", "S3_ENDPOINT_URL": "https://s3.example:9000"}
    path, filesystem, rule = ray_storage.resolve_train_storage(env, fs_module=fs)
    assert path == "artifacts/mlflow/ray-results" and "MLFLOW_DEFAULT_ARTIFACT_ROOT" in rule
    assert fs.calls[0][1]["endpoint_override"] == "s3.example:9000" and fs.calls[0][1]["scheme"] == "https"


def test_gcs_artifact_root_keeps_the_gke_behaviour():
    fs = _FS()
    path, filesystem, rule = ray_storage.resolve_train_storage(
        {"MLFLOW_DEFAULT_ARTIFACT_ROOT": "gs://avaloka-app-user-filestore/mlflow-artifacts"}, fs_module=fs)
    assert path == "avaloka-app-user-filestore/mlflow-artifacts/ray-results" and filesystem.kind == "gcs"


def test_real_aws_without_endpoint_uses_the_sdk_defaults():
    fs = _FS()
    path, filesystem, _ = ray_storage.resolve_train_storage({"DATA_SOURCE_URI": "s3://b/data/x.parquet"}, fs_module=fs)
    assert path == "b/data/ray-results" and filesystem.kind == "s3"
    assert "endpoint_override" not in fs.calls[0][1] and "access_key" not in fs.calls[0][1]


@pytest.mark.parametrize("explicit,expect_kind", [("gs://bkt/ckpt", "gcs"), ("s3://bkt/ckpt", "s3"), ("/mnt/shared/ckpt", None)])
def test_explicit_path_overrides_everything(explicit, expect_kind):
    fs = _FS()
    path, filesystem, rule = ray_storage.resolve_train_storage({**CHART_ENV, "RAY_TRAIN_STORAGE_PATH": explicit}, fs_module=fs)
    assert rule.startswith("RAY_TRAIN_STORAGE_PATH")
    assert (getattr(filesystem, "kind", None)) == expect_kind
    assert path == (explicit.split("://", 1)[1] if "://" in explicit else explicit)


def test_no_object_store_falls_back_to_tmp_and_says_single_node():
    fs = _FS()
    path, filesystem, rule = ray_storage.resolve_train_storage({}, fs_module=fs)
    assert path == "/tmp/ray-results" and filesystem is None and "single node" in rule and not fs.calls


def test_ray_job_uses_the_resolver():
    job = (pathlib.Path(__file__).resolve().parents[1] / "app/agents/mta_v2/training_docker_image/ray_job.py").read_text()
    assert "from ray_storage import resolve_train_storage" in job
    assert "resolve_train_storage()" in job
    assert "GcsFileSystem()" not in job, "the GCS-only branch is gone; ray_storage.py owns the rule"


def test_ray_image_can_read_the_charts_s3_store():
    """The training job loads its dataset with pandas/fsspec over s3://; without s3fs
    the first live training died at "[Data] Loading from s3://..." with
    "ImportError: Install s3fs to access S3". Pinned as requirements.txt pins it."""
    req = (pathlib.Path(__file__).resolve().parents[1] / "app/agents/mta_v2/training_docker_image/requirements.txt").read_text()
    pins = {line.split("==")[0]: line.split("==")[1] for line in req.splitlines() if "==" in line and not line.startswith("#")}
    app_req = (pathlib.Path(__file__).resolve().parents[1] / "requirements.txt").read_text()
    app_pins = {line.split("==")[0]: line.split("==")[1] for line in app_req.splitlines() if "==" in line and not line.startswith("#")}
    for pkg in ("s3fs", "aiobotocore", "boto3", "botocore"):
        assert pkg in pins, f"{pkg} missing from the Ray image requirements"
        assert pins[pkg] == app_pins[pkg], (pkg, pins[pkg], app_pins[pkg])
