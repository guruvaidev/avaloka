"""The model server opens only what it is told it may open.

Everything in the path and body of ``/models/{run_id}/load|predict`` is caller
data. CodeQL (1.0.0 release scan) traced it into ``os.path.isdir`` / ``os.walk``
/ ``onnxruntime`` in ``load_model``; a ``model_uri`` of ``/etc/passwd`` or
``file:///...`` was handed straight to the loader. These tests pin the rules:
identifiers are plain, filesystem URIs live under ``MODEL_SERVER_LOCAL_MODEL_ROOT``
or are refused, ``..`` never passes, and a legitimate model still loads.
"""
from __future__ import annotations

import importlib
import os
from types import SimpleNamespace

import pytest

pytest.importorskip("fastapi")


def _server():
    import app.serve.model_server as ms
    return importlib.reload(ms)


# local_source ---------------------------------------------------------------------------

@pytest.mark.parametrize("uri", ["runs:/r1/model_files/model.onnx", "models:/avaloka.u.m/3",
                                 "mlflow-artifacts:/1/abc/artifacts/model", "gs://bucket/model.onnx"])
def test_remote_uris_are_left_to_mlflow(uri, monkeypatch):
    monkeypatch.delenv("MODEL_SERVER_LOCAL_MODEL_ROOT", raising=False)
    assert _server().local_source(uri) is None


@pytest.mark.parametrize("uri", ["/etc/passwd", "file:///etc/passwd", "relative/model.onnx", "~/model.onnx"])
def test_without_a_root_no_filesystem_uri_is_served(uri, monkeypatch):
    monkeypatch.delenv("MODEL_SERVER_LOCAL_MODEL_ROOT", raising=False)
    ms = _server()
    with pytest.raises(ms.ModelRequestError, match="not served"):
        ms.local_source(uri)


@pytest.mark.parametrize("uri", ["../../etc/passwd", "a/../../etc/passwd", "file:///models/../etc/passwd",
                                 "runs:/r1/../../etc/passwd", "models:/../x/1"])
def test_a_dotdot_segment_is_refused_whatever_the_scheme(uri, tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_SERVER_LOCAL_MODEL_ROOT", str(tmp_path))
    ms = _server()
    with pytest.raises(ms.ModelRequestError, match="'..'"):
        ms.local_source(uri)


def test_paths_outside_the_root_are_refused_even_via_symlink(tmp_path, monkeypatch):
    root = tmp_path / "models"
    root.mkdir()
    outside = tmp_path / "outside.onnx"
    outside.write_bytes(b"x")
    (root / "escape.onnx").symlink_to(outside)
    monkeypatch.setenv("MODEL_SERVER_LOCAL_MODEL_ROOT", str(root))
    ms = _server()
    for uri in ("/etc/passwd", f"file://{outside}", str(outside), "escape.onnx", f"file://{root}/escape.onnx"):
        with pytest.raises(ms.ModelRequestError, match="outside the local model root"):
            ms.local_source(uri)


def test_a_model_under_the_root_resolves_in_all_three_spellings(tmp_path, monkeypatch):
    root = tmp_path / "models"
    (root / "u").mkdir(parents=True)
    good = root / "u" / "model.onnx"
    good.write_bytes(b"x")
    monkeypatch.setenv("MODEL_SERVER_LOCAL_MODEL_ROOT", str(root))
    ms = _server()
    assert ms.local_source("u/model.onnx") == str(good.resolve())
    assert ms.local_source(str(good)) == str(good.resolve())
    assert ms.local_source(f"file://{good}") == str(good.resolve())


def test_nul_and_non_strings_are_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_SERVER_LOCAL_MODEL_ROOT", str(tmp_path))
    ms = _server()
    for bad in ("a\x00b", "", 7, None):
        with pytest.raises(ms.ModelRequestError):
            ms.local_source(bad)  # type: ignore[arg-type]


# load_model -----------------------------------------------------------------------------

class _Opened:
    """Stands in for ``_Model``: records the path and claims to have loaded it."""
    paths: list = []
    loaded = True
    load_error = None

    def __init__(self, path):
        _Opened.paths.append(path)
        self.model_uri = None


def test_load_model_refuses_a_traversal_before_touching_any_path(tmp_path, monkeypatch):
    monkeypatch.setenv("MODEL_SERVER_LOCAL_MODEL_ROOT", str(tmp_path))
    ms = _server()
    _Opened.paths.clear()
    monkeypatch.setattr(ms, "_Model", _Opened)
    monkeypatch.setattr(ms, "_materialize", lambda *a, **k: pytest.fail("materialised a refused URI"))
    for uri in ("/etc/passwd", "../../etc/passwd", "file:///etc/passwd"):
        with pytest.raises(ms.ModelRequestError):
            ms.load_model("r1", uri)
    assert _Opened.paths == []


def test_load_model_still_opens_a_legitimate_local_model(tmp_path, monkeypatch):
    good = tmp_path / "model.onnx"
    good.write_bytes(b"0123456789")
    monkeypatch.setenv("MODEL_SERVER_LOCAL_MODEL_ROOT", str(tmp_path))
    ms = _server()
    _Opened.paths.clear()
    monkeypatch.setattr(ms, "_Model", _Opened)
    entry = ms.load_model("r1", "model.onnx")
    assert _Opened.paths == [str(good.resolve())]
    assert entry.flavor == "onnx" and entry.bytes == 13 and entry.model_uri == "model.onnx"


# the HTTP surface -----------------------------------------------------------------------

@pytest.fixture
def served(monkeypatch):
    from fastapi.testclient import TestClient
    monkeypatch.delenv("MODEL_SERVER_LOCAL_MODEL_ROOT", raising=False)
    ms = _server()
    loads = []

    def loader(run_id, uri):
        loads.append((run_id, uri))
        return ms.CacheEntry(model=SimpleNamespace(loaded=True, predict=lambda f: {"prediction": 1.0}),
                             bytes=10, model_uri=uri)

    client = TestClient(ms.create_app(cache=ms.ModelCache(budget_bytes=100, max_models=8), loader=loader))
    return SimpleNamespace(client=client, loads=loads)


@pytest.mark.parametrize("body", [
    {"model_uri": "/etc/passwd"},
    {"model_uri": "file:///etc/passwd"},
    {"model_uri": "../../etc/passwd"},
    {"model_uri": "runs:/r1/../../etc/passwd"},
    {"registered_name": "../../etc", "version": 1},
    {"registered_name": "avaloka.u.m", "version": "1/../../x"},
    {"registered_name": "a b", "version": 1},
    {"model_uri": 42},
])
def test_a_hostile_body_is_400_and_the_loader_is_never_called(served, body):
    for action in ("load", "predict"):
        r = served.client.post(f"/models/r1/{action}", json={"features": [1.0], **body})
        assert r.status_code == 400, (action, body, r.text)
        assert "error" in r.json()["detail"]
    assert served.loads == []


@pytest.mark.parametrize("run_id", ["..", "r1%2F..%2F..%2Fetc", "r1 x", "r1;x", "%00"])
def test_a_hostile_run_id_is_refused(served, run_id):
    # The router already 404s a run_id that carries a path separator; everything
    # that reaches the handler is a 400. Either way the loader never sees it.
    r = served.client.post(f"/models/{run_id}/load", json={})
    assert r.status_code in (400, 404), (run_id, r.text)
    assert served.loads == []


def test_a_plain_request_still_loads(served):
    r = served.client.post("/models/r2/load", json={"registered_name": "avaloka.u.m", "version": 2})
    assert r.status_code == 200
    assert served.loads == [("r2", "models:/avaloka.u.m/2")]
    r = served.client.post("/models/run-3_a.b/predict", json={"features": [1.0, 2.0]})
    assert r.status_code == 200
    assert served.loads[-1] == ("run-3_a.b", "runs:/run-3_a.b/model_files/model.onnx")
