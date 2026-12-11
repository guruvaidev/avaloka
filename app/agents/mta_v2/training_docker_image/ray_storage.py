"""Where Ray Train keeps its checkpoints for a training job (ray_job.py).

Ray Train writes every checkpoint to ``RunConfig(storage_path)`` from EVERY
worker, so on a cluster of more than one pod the path has to be an object store
or a shared filesystem; a local directory fails at the first ``train.report`` with
"Unable to set up cluster storage" (seen live on KubeRay, kind, 2026-11-28, with
the chart's SeaweedFS store: the job had only a GCS branch and fell back to
/tmp/ray-results).

Resolution order, from the job's environment (the shared Ray pods carry the
chart's ConfigMap and the object-store keys):

1. ``RAY_TRAIN_STORAGE_PATH`` -- an explicit ``gs://``, ``s3://`` or local path.
2. ``MLFLOW_DEFAULT_ARTIFACT_ROOT`` on ``gs://`` -- a sibling ``ray-results``
   prefix in that bucket (the behaviour the GKE sites rely on).
3. An S3-compatible store -- ``MLFLOW_DEFAULT_ARTIFACT_ROOT`` or ``DATA_SOURCE_URI``
   on ``s3://``, or ``S3_ENDPOINT_URL`` / ``AWS_ENDPOINT_URL`` with ``S3_BUCKET``
   (the chart's in-cluster store) -- ``<bucket>/ray-results`` through pyarrow's
   S3FileSystem, pointed at the endpoint (pyarrow does not read AWS_ENDPOINT_URL).
4. ``/tmp/ray-results``: single-node only, and said so.
"""
from __future__ import annotations

import os
from typing import Any, Mapping, Optional, Tuple
from urllib.parse import urlparse

RESULTS_DIR = "ray-results"


def _bucket_and_prefix(uri: str) -> Tuple[str, str]:
    """('bucket', 'dir/prefix') of an object URI; the last path component is dropped
    when it looks like a file (has an extension), as the GCS branch always did."""
    without_scheme = uri.split("://", 1)[1]
    parts = [p for p in without_scheme.split("/") if p]
    bucket, rest = parts[0], parts[1:]
    if rest and "." in rest[-1]:
        rest = rest[:-1]
    return bucket, "/".join(rest)


def _results_path(bucket: str, prefix: str) -> str:
    return f"{bucket}/{prefix}/{RESULTS_DIR}" if prefix else f"{bucket}/{RESULTS_DIR}"


def _s3_filesystem(env: Mapping[str, str], fs_module: Any):
    endpoint = (env.get("S3_ENDPOINT_URL") or env.get("AWS_ENDPOINT_URL") or "").strip()
    kwargs: dict = {"region": (env.get("AWS_REGION") or env.get("AWS_DEFAULT_REGION") or "us-east-1").strip()}
    access, secret = (env.get("AWS_ACCESS_KEY_ID") or "").strip(), (env.get("AWS_SECRET_ACCESS_KEY") or "").strip()
    if access and secret:
        kwargs["access_key"], kwargs["secret_key"] = access, secret
    if endpoint:
        parsed = urlparse(endpoint if "://" in endpoint else f"http://{endpoint}")
        kwargs["endpoint_override"] = parsed.netloc
        kwargs["scheme"] = parsed.scheme or "http"
    return fs_module.S3FileSystem(**kwargs)


def resolve_train_storage(env: Optional[Mapping[str, str]] = None, *, fs_module: Any = None
                          ) -> Tuple[str, Optional[Any], str]:
    """(storage_path, storage_filesystem or None, one line saying which rule applied)."""
    env = os.environ if env is None else env
    if fs_module is None:
        from pyarrow import fs as fs_module  # type: ignore[no-redef]

    explicit = (env.get("RAY_TRAIN_STORAGE_PATH") or "").strip().rstrip("/")
    artifact_root = (env.get("MLFLOW_DEFAULT_ARTIFACT_ROOT") or "").strip().rstrip("/")
    data_uri = (env.get("DATA_SOURCE_URI") or "").strip()
    endpoint = (env.get("S3_ENDPOINT_URL") or env.get("AWS_ENDPOINT_URL") or "").strip()

    if explicit.startswith("gs://"):
        return explicit[5:], fs_module.GcsFileSystem(), "RAY_TRAIN_STORAGE_PATH (gs://)"
    if explicit.startswith("s3://"):
        return explicit[5:], _s3_filesystem(env, fs_module), "RAY_TRAIN_STORAGE_PATH (s3://)"
    if explicit:
        return explicit, None, "RAY_TRAIN_STORAGE_PATH (local or shared filesystem path)"

    if artifact_root.startswith("gs://"):
        return _results_path(*_bucket_and_prefix(artifact_root)), fs_module.GcsFileSystem(), \
            "sibling of MLFLOW_DEFAULT_ARTIFACT_ROOT (gs://)"

    s3_source = next((u for u in (artifact_root, data_uri) if u.startswith("s3://")), "")
    if s3_source:
        return _results_path(*_bucket_and_prefix(s3_source)), _s3_filesystem(env, fs_module), \
            f"S3 bucket of {'MLFLOW_DEFAULT_ARTIFACT_ROOT' if s3_source == artifact_root else 'DATA_SOURCE_URI'}"
    bucket = (env.get("S3_BUCKET") or "").strip()
    if endpoint and bucket:
        return _results_path(bucket, ""), _s3_filesystem(env, fs_module), "S3_ENDPOINT_URL + S3_BUCKET"

    return "/tmp/ray-results", None, \
        "local /tmp (no object store configured: works on a single node only; set RAY_TRAIN_STORAGE_PATH)"
