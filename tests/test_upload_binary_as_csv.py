"""Upload and registration refuse compressed bytes under a CSV or TSV name.

The extension was the only gate, so a gzip named .csv reached the header
fixer and the sampler; depending on the timestamp in its header the sampler
panicked or the fallback reader returned one row of mojibake as the dataset.
"""
from __future__ import annotations

import gzip
import io
import sys
import types
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

import app.api.server as server

try:  # tests/ as a package, or tests/ on sys.path (pytest rootdir insertion)
    from tests.server_harness import SESSIONS, client, make_auth_headers  # noqa: F401
except ImportError:
    from server_harness import SESSIONS, client, make_auth_headers  # noqa: F401


@pytest.mark.parametrize("name", ["spend.csv", "spend.tsv"])
@pytest.mark.parametrize("mtime", [1796000000, 1796065595, 1796014602])
def test_gzip_under_a_text_name_is_refused(client: TestClient, name, mtime):
    before = len(SESSIONS)
    resp = client.post(
        "/api/upload",
        files={"file": (name, gzip.compress(b"customer,spend\n" * 200, mtime=mtime), "text/csv")},
        headers=make_auth_headers("binary-as-text"),
    )

    assert resp.status_code == 422, resp.text
    detail = resp.json()["detail"]
    assert name in detail and "gzip" in detail
    assert len(SESSIONS) == before


GZIPPED = gzip.compress(b"customer,spend\n" * 200, mtime=1796065595)
PLAIN = b"customer,spend\n" + b"".join(b"C%d,%d\n" % (i, i) for i in range(50))


def _files() -> set:
    root = Path(server.TMP_ROOT)
    return {str(p) for p in root.rglob("*")} if root.exists() else set()


@pytest.fixture
def bucket(monkeypatch):
    """A fake object store, for the download path and the GCS head stream."""
    state = {"head": b"", "object": None, "downloads": 0}

    def content() -> bytes:
        return state["head"] if state["object"] is None else state["object"]

    class FakeFS:
        def __init__(self, *args, **kwargs):
            pass

        def open(self, path, mode="r", encoding=None, errors=None):
            raw = io.BytesIO(state["head"])
            return raw if "b" in mode else io.TextIOWrapper(
                raw, encoding=encoding, errors=errors, newline="")

        def info(self, path):
            return {"size": len(state["head"])}

    class Store:
        def get_file(self, key, dest):
            state["downloads"] += 1
            Path(dest).write_bytes(content())

    async def store_for(storage_uri, conn):
        return Store(), ""

    monkeypatch.setitem(sys.modules, "gcsfs", types.SimpleNamespace(GCSFileSystem=FakeFS))
    monkeypatch.setattr(server, "_store_from_connection_uri", store_for)
    return state


def _register(client, scheme: str, key: str):
    return client.post(
        "/api/register-existing-storage",
        json={"connection_id": "c", "storage_uri": f"{scheme}://bkt", "key": key},
        headers=make_auth_headers("binary-registered"),
    )


@pytest.mark.parametrize("scheme", ["s3", "gs"])
@pytest.mark.parametrize("ext", ["csv", "tsv"])
@pytest.mark.parametrize("blob, kind", [
    pytest.param(GZIPPED, "gzip", id="gzip"),
    pytest.param(b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4, "PNG", id="png"),
])
def test_registering_binary_content_is_refused_and_keeps_nothing(
        client: TestClient, bucket, scheme, ext, blob, kind):
    bucket["head"] = blob
    sessions, files = len(SESSIONS), _files()

    resp = _register(client, scheme, f"spend.{ext}")

    assert resp.status_code == 422, resp.text
    assert f"spend.{ext}" in resp.json()["detail"] and kind in resp.json()["detail"]
    assert len(SESSIONS) == sessions
    assert _files() == files
    if scheme == "gs":
        assert bucket["downloads"] == 0, "the head alone must be enough to refuse"


def test_the_downloaded_copy_is_checked_after_a_gcs_head_that_passed(client: TestClient, bucket):
    bucket["head"], bucket["object"] = PLAIN, GZIPPED
    sessions, files = len(SESSIONS), _files()

    resp = _register(client, "gs", "spend.csv")

    assert resp.status_code == 422, resp.text
    assert len(SESSIONS) == sessions and _files() == files


@pytest.mark.parametrize("scheme", ["s3", "gs"])
def test_registering_a_plain_csv_still_works(client: TestClient, bucket, scheme):
    bucket["head"] = PLAIN
    resp = _register(client, scheme, "spend.csv")
    assert resp.status_code == 200, resp.text


#: Text for the first 64 KiB, then not: the byte check passes it, and so does
#: the GCS head. What happens when the readers get there is what is tested.
HEAD_OF_TEXT = b"a,b\n" + b"1,2\n" * 20000


@pytest.mark.parametrize("scheme", ["s3", "gs"])
@pytest.mark.parametrize("blob", [
    pytest.param(b"a,b\n1,2\n3,4\n" + b"\x00" * 300000, id="one-huge-field"),
    pytest.param(HEAD_OF_TEXT + GZIPPED, id="gzip-after-64k"),
    pytest.param(HEAD_OF_TEXT + bytes(range(128, 256)) * 64, id="high-bytes-after-64k"),
])
def test_a_file_no_reader_can_finish_is_refused_and_keeps_nothing(
        client: TestClient, bucket, monkeypatch, scheme, blob):
    monkeypatch.setattr(server, "sample_with_profiling", lambda **kwargs: {"error": "unreadable"})
    bucket["head"] = blob
    sessions, files = len(SESSIONS), _files()

    resp = _register(client, scheme, "spend.csv")

    assert resp.status_code == 422, resp.text
    assert "could not be read as CSV" in resp.json()["detail"]
    assert len(SESSIONS) == sessions and _files() == files


class PanicException(BaseException):
    """Stands in for pyo3_runtime.PanicException, which has no importable home."""


def _panic(**kwargs):
    raise PanicException("called `Result::unwrap()` on an `Err` value")


@pytest.mark.parametrize("route", ["upload", "s3", "gs"])
def test_a_reader_panic_is_a_clean_error(client: TestClient, bucket, monkeypatch, route):
    monkeypatch.setattr(server, "sample_with_profiling", _panic)
    bucket["head"] = PLAIN
    sessions, files = len(SESSIONS), _files()

    if route == "upload":
        resp = client.post("/api/upload", files={"file": ("spend.csv", PLAIN, "text/csv")},
                           headers=make_auth_headers("binary-panic"))
    else:
        resp = _register(client, route, "spend.csv")

    assert resp.status_code == 422, resp.text
    assert "could not be read" in resp.json()["detail"]
    assert len(SESSIONS) == sessions and _files() == files


@pytest.mark.parametrize("stop", [KeyboardInterrupt, SystemExit, ValueError])
def test_only_a_panic_is_translated(stop):
    def sampler(**kwargs):
        raise stop()

    with pytest.raises(stop):
        server._sampler_call(sampler)
