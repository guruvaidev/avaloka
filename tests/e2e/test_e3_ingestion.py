"""
Plan suite E3 -- data ingestion: upload format matrix, connector matrix, upload
limits, multi-file semantics, filename hygiene and alternate destination inputs.

Everything in this module runs hermetically (in-process app over the fake blob
store / cache / graph from tests/test_server_unit.py). Two legs are
deployed-only and skip otherwise:

  * the byte/count limit cases, which narrow the pinned plan's limits
    (server.limits_for) instead of generating 100MB payloads -- meaningless
    against a remote process, so they run hermetically and skip when deployed;
  * the E3.13 tenant-isolation leg, which needs a real storage backend to prove
    whether a client-supplied destination URI can escape the caller's tenant.

Two corrections the ingestion plan gets wrong, both encoded below:

  * delta and iceberg are NOT accepted by POST /api/upload -- they are not in
    SUPPORTED_UPLOAD_EXTS and get 415 (app/api/server.py:299, 958-964);
  * the upload whitelist and the file_handler connector table are DIFFERENT
    sets. tsv and orc pass the upload gate but have no connector, which is the
    defect pinned by E3.01c.
"""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Set, Tuple

import pytest

import app.api.server as server
from app.api.helpers import _alias_from_filename, _filename_ext
from file_handler import handler as fh
from file_handler.handler import FileHandler

from tests.e2e.conftest import HERMETIC_PLAN, ApiClient, requires_deployed

CSV_BYTES = b"a,b\n1,2\n3,4\n"

# app/api/server.py -- the upload gate's whitelist, frozen here so a format
# silently added or dropped breaks this suite. Eleven tabular formats (jsonl
# and ndjson since 2026-10-17) plus the bounded complex set from #507.
EXPECTED_UPLOAD_EXTS = {
    "csv", "tsv", "json", "jsonl", "ndjson", "xml", "parquet", "avro", "orc", "xls", "xlsx",
    "pdf", "jpg", "jpeg", "png", "tif", "tiff", "bmp", "webp",
    "mp4", "mov", "mkv", "avi", "webm", "m4v",
}

# file_handler/handler.py:36-52 -- connectors whose __init__ touches nothing.
LAZY_CONNECTORS: Dict[str, str] = {
    "csv": "CSVConnector",
    # `tsv` is a declared upload extension that `get_connector` had no branch
    # for, so FileHandler rejected it by name even once the delimiter sniffer
    # worked. The sniff sits behind a property, so construction still does no
    # I/O and this stays in the lazy set.
    "tsv": "CSVConnector",
    "excel": "ExcelConnector",
    "xlsx": "ExcelConnector",
    "xls": "ExcelConnector",
    "avro": "AvroConnector",
    "json": "JSONConnector",
    "xml": "XMLConnector",
}

# These open a real table/catalog in __init__, so dispatch is checked with a
# recording stand-in rather than a real Delta/Iceberg/Parquet fixture.
EAGER_CONNECTORS: Dict[str, str] = {
    "parquet": "ParquetConnector",
    "orc": "OrcConnector",
    "delta": "DeltaConnector",
    "iceberg": "IcebergConnector",
}

ALL_CONNECTOR_CLASSES: Tuple[str, ...] = (
    "CSVConnector",
    "ExcelConnector",
    "AvroConnector",
    "JSONConnector",
    "ParquetConnector",
    "DeltaConnector",
    "IcebergConnector",
    "XMLConnector",
    "OrcConnector",
)


def _require_hermetic(api: ApiClient, reason: str) -> None:
    if api.mode != "hermetic":
        pytest.skip(f"{reason} (only observable in the in-process hermetic app)")


@pytest.fixture(autouse=True)
def fake_store(request: pytest.FixtureRequest, monkeypatch: pytest.MonkeyPatch) -> Iterator[Any]:
    """Re-bind storage_service.blob_store to the fake the harness's URI resolver already returns.

    The harness installs the fake store before building the TestClient, but entering the client
    runs the app lifespan, and app/api/config.py:66 calls storage_service.init_blob_store() which
    replaces it with the real backend. server._store_and_key_from_uri stays faked, so writes go to
    the real bucket and the read-back looks in the fake -- every upload 500s on "Failed to create
    working copy from storage". Calling the patched resolver hands back the very store the harness
    built, so writes and reads agree again.

    The same lifespan leaves _schedule_small_file_persistence live, which would post profiles to
    a real Supabase project if real credentials were loaded (e.g. a developer's .env); in CI none
    are set and the call ends at "Supabase env vars not set". It is stubbed out here (and in
    tests/e2e/conftest.py) so ingestion tests never depend on that.
    """
    if "api" not in request.fixturenames:
        yield None
        return

    api: ApiClient = request.getfixturevalue("api")
    if api.mode != "hermetic":
        yield None
        return

    from app.services import storage_service

    store, _ = server._store_and_key_from_uri("gs://fake-bucket/fake-key", None)
    assert hasattr(store, "objects"), "harness no longer resolves URIs to the in-memory fake store"
    monkeypatch.setattr(storage_service, "blob_store", store, raising=False)
    monkeypatch.setattr(
        server, "_schedule_small_file_persistence", lambda **kw: None, raising=False
    )
    yield store


def _upload_single(
    api: ApiClient,
    filename: str,
    payload: bytes = CSV_BYTES,
    *,
    user: str = "e3-user",
    content_type: str = "application/octet-stream",
    headers: Optional[Dict[str, str]] = None,
    data: Optional[Dict[str, str]] = None,
):
    return api.post(
        "/api/upload",
        user=user,
        headers=headers,
        files={"file": (filename, payload, content_type)},
        data=data or {},
    )


def _upload_many(
    api: ApiClient,
    items: List[Tuple[str, bytes]],
    *,
    user: str = "e3-user",
    content_type: str = "text/csv",
):
    files = [("files", (name, body, content_type)) for name, body in items]
    return api.post("/api/upload", user=user, files=files, data={})


def _blob_keys(store: Any) -> Set[str]:
    return set(store.objects.keys())


def _make_recorder(class_name: str) -> Any:
    return type(class_name, (), {"__init__": lambda self, *a, **kw: None})


def _stub_all_connectors(monkeypatch: pytest.MonkeyPatch) -> None:
    for class_name in ALL_CONNECTOR_CLASSES:
        monkeypatch.setattr(fh, class_name, _make_recorder(class_name), raising=True)


# ---------------------------------------------------------------------------
# E3.01a -- the upload-endpoint format matrix
# ---------------------------------------------------------------------------


def test_e3_01a_supported_upload_exts_frozen() -> None:
    """SUPPORTED_UPLOAD_EXTS is exactly the whitelisted set; delta/iceberg are deferred, not accepted."""
    assert server.SUPPORTED_UPLOAD_EXTS == EXPECTED_UPLOAD_EXTS
    assert "delta" not in server.SUPPORTED_UPLOAD_EXTS
    assert "iceberg" not in server.SUPPORTED_UPLOAD_EXTS


@pytest.mark.parametrize("ext", sorted(EXPECTED_UPLOAD_EXTS))
def test_e3_01a_accepted_extension_passes_the_gate(api: ApiClient, ext: str) -> None:
    """Every whitelisted extension gets past the 415 gate (later sampling failures are a different contract)."""
    resp = _upload_single(api, f"sample.{ext}")
    assert resp.status_code != 415, resp.text


@pytest.mark.parametrize("ext", ["delta", "iceberg", "exe", "py", "xyz"])
def test_e3_01a_unlisted_extension_rejected_415(api: ApiClient, ext: str) -> None:
    """Anything outside the whitelist -- including delta/iceberg -- is rejected 415 with a supported-list hint."""
    resp = _upload_single(api, f"sample.{ext}")
    assert resp.status_code == 415, resp.text
    detail = resp.json()["detail"]
    assert f".{ext} is not supported yet" in detail
    assert ".csv" in detail


def test_e3_01a_extensionless_unknown_content_type_rejected_415(api: ApiClient) -> None:
    """No extension and an unmapped content-type resolves to no ext -> 415 'this file type'."""
    resp = _upload_single(api, "payload", content_type="application/x-tar")
    assert resp.status_code == 415, resp.text
    assert "this file type is not supported yet" in resp.json()["detail"]


@pytest.mark.parametrize("ext", ["delta", "iceberg", "exe"])
def test_e3_01a_register_existing_storage_enforces_same_whitelist(api: ApiClient, ext: str) -> None:
    """POST /api/register-existing-storage applies SUPPORTED_UPLOAD_EXTS to the object key too."""
    resp = api.post(
        "/api/register-existing-storage",
        user="e3-register",
        json={
            "storage_uri": "gs://external-bucket/some-prefix",
            "key": f"foo.{ext}",
            "connection_id": "conn-1",
            "schema_json": None,
        },
    )
    assert resp.status_code == 415, resp.text
    assert f".{ext} is not supported yet" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# E3.01b -- the connector matrix is a different set
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("file_type,class_name", sorted(LAZY_CONNECTORS.items()))
def test_e3_01b_connector_matrix_lazy_types(file_type: str, class_name: str) -> None:
    """get_connector dispatches csv/excel/xlsx/xls/avro/json/xml to their real connector classes."""
    connector = FileHandler.get_connector("does-not-need-to-exist", file_type)
    assert connector is not None
    assert type(connector).__name__ == class_name


@pytest.mark.parametrize("file_type,class_name", sorted(EAGER_CONNECTORS.items()))
def test_e3_01b_connector_matrix_eager_types(
    monkeypatch: pytest.MonkeyPatch, file_type: str, class_name: str
) -> None:
    """parquet/delta/iceberg also dispatch; their readers open real tables so dispatch is checked via a stand-in."""
    monkeypatch.setattr(fh, class_name, _make_recorder(class_name), raising=True)
    connector = FileHandler.get_connector("does-not-need-to-exist", file_type, iceberg_properties={})
    assert connector is not None
    assert type(connector).__name__ == class_name


@pytest.mark.parametrize("file_type", ["exe", "sqlite", "hudi", ""])
def test_e3_01b_connector_matrix_has_no_connector(file_type: str) -> None:
    """Anything the product does not declare falls off the end and returns None.

    ``tsv`` and ``orc`` were in this list. They are declared upload extensions,
    so asserting they have no connector was pinning the defect rather than the
    contract -- and it would have failed the fix that closed it. They now
    dispatch and are covered by the matrices above; what belongs here is only
    what the product genuinely does not accept.
    """
    assert FileHandler.get_connector("does-not-need-to-exist", file_type) is None


def test_e3_01b_filehandler_raises_documented_error_without_connector(tmp_path: Path) -> None:
    """FileHandler turns a missing connector into a TypeError naming the extension.

    The fixture was a ``.tsv``, which now reads. Using an undeclared extension
    keeps the check about the error path instead of about a format the product
    offers.
    """
    sample = tmp_path / "sample.sav"
    sample.write_bytes(b"not a supported format")
    with pytest.raises(TypeError) as exc:
        FileHandler(str(sample), "sav")
    message = str(exc.value)
    assert "aren't supported" in message
    assert "sav" in message, (
        f"the error must name the extension, not the filename: {message!r}")


# ---------------------------------------------------------------------------
# E3.01c -- DEFECT: the two matrices disagree
# ---------------------------------------------------------------------------


def _upload_exts_without_connector(tmp_path: Path) -> Set[str]:
    """The accepted extensions the upload path cannot read.

    The oracle is the reader /api/upload actually dispatches to
    (``sample_with_profiling``): a complex source (``COMPLEX_SOURCE_TYPES``:
    pdf, images, video) goes to ``avaloka.io.load_dataset``, which routes a
    path by ``detect_complex_format`` -- so that predicate is asked, on the
    same empty file, whether it knows the extension; everything else goes to
    ``_load_file_with_daft``, whose format dispatch ends in
    ``ValueError("Unsupported source type ...")``. That branch is reached by
    calling it on an empty file of each extension: a reader that exists fails
    on the empty bytes with its own error, which is not what this test is
    about; only the dispatcher's refusal counts as "no connector".
    ``FileHandler.get_connector`` used to be the oracle, but it is one of the
    daft loader's readers (avro) now, not the gate behind the upload path.
    """
    from app.agents import sampling_agent_daft as sampler
    from avaloka.io.complex import detect_complex_format

    missing: Set[str] = set()
    for ext in server.SUPPORTED_UPLOAD_EXTS:
        empty = tmp_path / f"x.{ext}"
        empty.write_bytes(b"")
        if ext in sampler.COMPLEX_SOURCE_TYPES:
            if detect_complex_format(empty) is None:
                missing.add(ext)
            continue
        try:
            sampler._load_file_with_daft(str(empty), ext)
        except ImportError:
            raise  # Daft missing: the check cannot run, say so rather than pass
        except ValueError as exc:
            if "Unsupported source type" in str(exc):
                missing.add(ext)
        except Exception:  # noqa: BLE001  (a real reader choking on an empty file)
            pass
    return missing


def test_e3_01c_every_accepted_upload_ext_has_a_connector(tmp_path: Path) -> None:
    """Every extension the upload gate accepts must have a reader behind it.

    This was ``xfail(strict=True)`` while tsv and orc had none. Two things had
    to change together, and the second is the reason this comment is long:
    ``OrcConnector`` was absent from ``ALL_CONNECTOR_CLASSES``, so
    ``_stub_all_connectors`` left it real, the un-stubbed constructor raised
    ``FileNotFoundError`` on the fake path, and ``xfail`` swallowed *that* as
    the expected failure. The test would have gone on reporting xfailed after
    the defect was fixed -- a check whose passing state and whose broken state
    look identical, which is the shape this repo keeps shipping. Adding
    ``OrcConnector`` to the stub list is what makes the assertion real.

    1.7 then widened the accepted set (jsonl/ndjson, pdf, images, video) and
    moved the upload path's reading off ``FileHandler`` (Daft and
    ``avaloka.io`` read them), so the oracle followed the code: see
    ``_upload_exts_without_connector``. This file was not in the gate on
    the 2.0 line (tests/e2e was auto-marked ``integration`` until fde45c93), so
    the stale oracle went unnoticed there.
    """
    missing = _upload_exts_without_connector(tmp_path)
    assert missing == set(), (
        f"these declared upload extensions have no reader: {sorted(missing)}. "
        "The upload gate accepts them, so sampling fails with "
        "\"Unsupported source type\" after a 200.")


# ---------------------------------------------------------------------------
# E3.02 -- multi-file upload semantics
# ---------------------------------------------------------------------------


def test_e3_02_pins_multi_file_all_register(api: ApiClient) -> None:
    """files[] is supported: N good files become N sibling datasets under one group session and one thread."""
    resp = _upload_many(api, [("alpha.csv", CSV_BYTES), ("beta.csv", CSV_BYTES)], user="e3-multi")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["session_id"]
    datasets = body["datasets"]
    assert len(datasets) == 2
    assert len({d["dataset_id"] for d in datasets}) == 2
    assert [d["alias"] for d in datasets] == ["alpha", "beta"]


def test_e3_02_pins_all_or_nothing_failure(api: ApiClient) -> None:
    """One bad file aborts the whole batch: a single 400 naming the problem, no per-file
    report, and nothing of the good file kept -- no session, no stored object, nothing
    under TMP_ROOT (the rollback in server.py's upload handler, plus the finalizer that
    deletes an in-flight object once its session is gone).

    Re-pinned for 1.6 from ">= 500": an empty file has been a 400 since DEFECT E3.03a
    was fixed (7e0eee99). The old assertion only ever passed on the harness's 503 from
    a clobbered cache, and with delete_session unfaked the rollback was unobservable."""
    _require_hermetic(api, "inspecting the in-process stores after the rollback")
    import time

    from app.services import storage_service
    from tests import test_server_unit as si

    resp = _upload_many(api, [("good.csv", CSV_BYTES), ("broken.csv", b"")], user="e3-multi-fail")
    assert resp.status_code == 400, resp.text
    assert resp.json() == {"detail": "Empty Dataset Provided \u2014 the file has no data rows."}

    store = storage_service.blob_store
    deadline = time.monotonic() + 3.0
    while store.objects and time.monotonic() < deadline:
        time.sleep(0.05)
    assert si.SESSIONS == {}, f"sessions kept after a rejected batch: {list(si.SESSIONS)}"
    assert dict(store.objects) == {}, f"objects kept after a rejected batch: {list(store.objects)}"
    assert [p for p in server.TMP_ROOT.rglob("*")] == [], "files left under TMP_ROOT"


def test_e3_02_pins_single_file_field_keeps_flat_response(api: ApiClient) -> None:
    """The legacy `file` field still returns the flat UploadResponse, not MultiUploadResponse."""
    resp = _upload_single(api, "solo.csv", user="e3-single", content_type="text/csv")
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["dataset_id"]
    assert body["session_id"]
    assert "schema" in body and "rows_sampled" in body


# ---------------------------------------------------------------------------
# E3.03 -- upload limits
# ---------------------------------------------------------------------------


# Upload limits are per plan (app/core/plan_limits.py, enforced in /api/upload by
# check_sizes since 71723a78). The hermetic harness pins the plan to
# conftest.HERMETIC_PLAN ("free"); these tests replace limits_for with that plan's
# limits narrowed to a few bytes, rather than generating 100 MB payloads.


def _narrow_limits(monkeypatch: pytest.MonkeyPatch, **overrides: Any) -> Any:
    import dataclasses

    from app.core.plan_limits import limits_for

    limits = dataclasses.replace(limits_for(HERMETIC_PLAN), **overrides)
    monkeypatch.setattr(server, "limits_for", lambda plan: limits, raising=True)
    return limits


def _limit_body(resp: Any) -> Dict[str, Any]:
    assert resp.status_code == 413, resp.text
    detail = resp.json()["detail"]
    assert detail["code"] == "plan_limit_exceeded" and detail["plan"] == HERMETIC_PLAN, detail
    return detail


def test_e3_03_limit_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    """The plan limits /api/upload enforces, with no env overrides: Free is 100 MB per
    upload and per file, paid plans 200 MB per upload and 100 MB per file, all 10 files."""
    for name in ("AVALOKA_MAX_UPLOAD_TOTAL_BYTES", "AVALOKA_MAX_UPLOAD_FILE_BYTES",
                 "AVALOKA_MAX_UPLOAD_FILES", "AVALOKA_FREE_MAX_TOTAL_BYTES"):
        monkeypatch.delenv(name, raising=False)
    from app.core.plan_limits import limits_for

    mb = 1024 * 1024
    free = limits_for("free")
    assert (free.max_total_bytes, free.max_file_bytes, free.max_files) == (100 * mb, 100 * mb, 10)
    for plan in ("professional", "enterprise"):
        paid = limits_for(plan)
        assert (paid.max_total_bytes, paid.max_file_bytes, paid.max_files) == (200 * mb, 100 * mb, 10)


def test_e3_03_over_per_file_limit_413(api: ApiClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Free plan: a file one byte over max_file_bytes is refused 413 with a file_size body."""
    _require_hermetic(api, "patching the plan limits")
    limits = _narrow_limits(monkeypatch, max_file_bytes=len(CSV_BYTES) - 1)
    detail = _limit_body(_upload_single(api, "big.csv", user="e3-limit"))
    assert (detail["reason"], detail["limit"], detail["actual"]) == (
        "file_size", limits.max_file_bytes, len(CSV_BYTES))


def test_e3_03_exactly_at_per_file_limit_not_rejected(
    api: ApiClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Free plan: the comparison is strict '>', so a file exactly at max_file_bytes is accepted."""
    _require_hermetic(api, "patching the plan limits")
    _narrow_limits(monkeypatch, max_file_bytes=len(CSV_BYTES))
    resp = _upload_single(api, "exact.csv", user="e3-limit-exact")
    assert resp.status_code == 200, resp.text


def test_e3_03_over_total_limit_413(api: ApiClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Free plan: each file fits but the two together exceed max_total_bytes -> 413 total_size."""
    _require_hermetic(api, "patching the plan limits")
    limits = _narrow_limits(monkeypatch, max_file_bytes=1 << 20, max_total_bytes=len(CSV_BYTES))
    resp = _upload_many(api, [("one.csv", CSV_BYTES), ("two.csv", CSV_BYTES)], user="e3-limit-total")
    detail = _limit_body(resp)
    assert (detail["reason"], detail["limit"], detail["actual"]) == (
        "total_size", limits.max_total_bytes, 2 * len(CSV_BYTES))


def test_e3_03_too_many_files_413(api: ApiClient) -> None:
    """Free plan, real limits: one file over max_files (10) is refused 413 file_count."""
    from app.core.plan_limits import limits_for

    max_files = limits_for(HERMETIC_PLAN).max_files
    items = [(f"f{i}.csv", CSV_BYTES) for i in range(max_files + 1)]
    detail = _limit_body(_upload_many(api, items, user="e3-limit-count"))
    assert (detail["reason"], detail["limit"], detail["actual"]) == (
        "file_count", max_files, max_files + 1)
    assert detail["message"].startswith("Too many files")


def test_e3_03_exactly_max_files_not_rejected(api: ApiClient, monkeypatch: pytest.MonkeyPatch) -> None:
    """Free plan: the file-count check is also strict '>', so exactly max_files is accepted."""
    _require_hermetic(api, "patching the plan limits")
    _narrow_limits(monkeypatch, max_files=2)
    resp = _upload_many(api, [("a.csv", CSV_BYTES), ("b.csv", CSV_BYTES)], user="e3-limit-count-exact")
    assert resp.status_code == 200, resp.text


def test_e3_03_no_file_at_all_422(api: ApiClient) -> None:
    """Neither `file` nor `files` present -> 422, not a 5xx."""
    resp = api.post("/api/upload", user="e3-nofile", data={"schema_json": ""}, files=[])
    assert resp.status_code == 422, resp.text


# ---------------------------------------------------------------------------
# E3.03a -- DEFECT: the 0-byte file
# ---------------------------------------------------------------------------


# DEFECT E3.03a (P0) is fixed: both "no samples" sites in POST /api/upload now
# raise 400 instead of 500, so an empty upload names the caller's mistake.
def test_e3_03a_zero_byte_upload_is_client_error(api: ApiClient) -> None:
    """Intended: a 0-byte upload is the caller's error and must return a clean 4xx, never a 5xx."""
    resp = _upload_single(api, "empty.csv", payload=b"", user="e3-empty")
    assert 400 <= resp.status_code < 500, f"{resp.status_code}: {resp.text}"


def test_e3_03a_pins_current_zero_byte_response(api: ApiClient) -> None:
    """Pins the 0-byte contract. Was 500 while E3.03a was open; now 400."""
    resp = _upload_single(api, "empty.csv", payload=b"", user="e3-empty-pin")
    assert resp.status_code == 400, resp.text
    assert "Empty Dataset Provided" in resp.json()["detail"]


# ---------------------------------------------------------------------------
# E3.11 -- filename hygiene
# ---------------------------------------------------------------------------


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("../../etc/passwd.csv", "csv"),
        ("..\\..\\windows\\system32\\evil.CSV", "csv"),
        ("/absolute/path/data.Parquet", "parquet"),
        ("archive.tar.gz", "gz"),
        ("no-extension", ""),
        (".hidden", ""),
        ("trailing.", ""),
        (None, ""),
        ("", ""),
    ],
)
def test_e3_11_filename_ext_normalises(filename: Optional[str], expected: str) -> None:
    """_filename_ext takes only the final suffix, lowercased, dot-stripped, and never a path component."""
    assert _filename_ext(filename) == expected


@pytest.mark.parametrize(
    "filename,expected",
    [
        ("../../etc/passwd.csv", "passwd"),
        ("..\\..\\evil.csv", "evil"),
        ("/absolute/path/sales-2024.csv", "sales_2024"),
        ("my file (final).csv", "my_file__final"),
        ("____.csv", "dataset"),
        ("...csv", "dataset"),
        ("", "dataset"),
        ("données_日本.csv", "données_日本"),
        ("a" * 255 + ".csv", "a" * 255),
    ],
)
def test_e3_11_alias_from_filename_sanitises(filename: str, expected: str) -> None:
    """_alias_from_filename keeps only alnum/underscore from the stem and falls back to 'dataset'."""
    assert _alias_from_filename(filename) == expected


def test_e3_11_alias_never_contains_path_separators() -> None:
    """No sanitised alias can carry a separator or dot-dot into a later path join."""
    for hostile in [
        "../../etc/passwd.csv",
        "..\\..\\boot.ini.csv",
        "/etc/shadow.csv",
        "a/../../b.csv",
        "%2e%2e%2fetc%2fpasswd.csv",
    ]:
        alias = _alias_from_filename(hostile)
        assert "/" not in alias and "\\" not in alias and ".." not in alias
        assert alias == "".join(ch for ch in alias if ch.isalnum() or ch == "_")


def test_e3_11_duplicate_filenames_get_distinct_aliases(api: ApiClient) -> None:
    """Two files with the same name in one batch are de-duplicated deterministically (alias, alias_2)."""
    resp = _upload_many(api, [("data.csv", CSV_BYTES), ("data.csv", CSV_BYTES)], user="e3-dupe")
    assert resp.status_code == 200, resp.text
    aliases = [d["alias"] for d in resp.json()["datasets"]]
    assert aliases == ["data", "data_2"]


@pytest.mark.parametrize(
    "filename",
    [
        "../../../../etc/passwd.csv",
        "..\\..\\..\\windows\\system32\\drivers\\etc\\hosts.csv",
        "/etc/shadow.csv",
        "données_日本.csv",
        "a" * 200 + ".csv",
    ],
)
def test_e3_11_hostile_filename_writes_nothing_outside_tmp_root(
    api: ApiClient, fake_store: Any, filename: str
) -> None:
    """A hostile upload filename never becomes a path component: bytes land at TMP_ROOT/upload_<uuid>.<ext>."""
    _require_hermetic(api, "inspecting the server's TMP_ROOT on disk")

    tmp_root = Path(server.TMP_ROOT).resolve()
    sandbox = tmp_root.parent
    before = {p for p in sandbox.rglob("*") if p.is_file()}
    escape_targets = [tmp_root, *list(tmp_root.parents)[:4]]
    basename = Path(filename.replace("\\", "/")).name
    before_escapes = {d: set(p.name for p in d.iterdir()) for d in escape_targets if d.is_dir()}

    resp = _upload_many(api, [(filename, CSV_BYTES)], user="e3-hostile")
    assert resp.status_code == 200, resp.text

    created = {p for p in sandbox.rglob("*") if p.is_file()} - before
    assert created, "upload wrote nothing at all -- the escape check would be vacuous"
    for path in created:
        assert tmp_root in path.resolve().parents, f"{path} escaped TMP_ROOT"

    for directory, names in before_escapes.items():
        new_names = set(p.name for p in directory.iterdir()) - names
        assert basename not in new_names, f"{basename} materialised in {directory}"

    alias = resp.json()["datasets"][0]["alias"]
    assert "/" not in alias and "\\" not in alias and ".." not in alias

    for key in _blob_keys(fake_store):
        assert ".." not in key
        assert not key.startswith("/")


# ---------------------------------------------------------------------------
# E3.13 -- client-chosen destinations (no plan coverage)
# ---------------------------------------------------------------------------


def test_e3_13_pins_x_storage_uri_header_selects_destination(api: ApiClient, fake_store: Any) -> None:
    """Pins that the X-Storage-URI request header is honoured as the write destination (server.py:886).

    Open tenant-boundary question this test deliberately does NOT answer: nothing between
    _resolve_user_id and the put_file call ties the caller's identity to the URI they supplied,
    so a caller can name any bucket/prefix the service account can reach. Hermetically the fake
    store cannot prove a cross-tenant write, so this leg only asserts that the header controls
    the object key; the isolation leg is test_e3_13_header_cannot_cross_tenant_boundary.
    """
    _require_hermetic(api, "inspecting the fake blob store's keys")

    before = _blob_keys(fake_store)
    _upload_single(
        api,
        "routed.csv",
        user="e3-header",
        headers={"X-Storage-URI": "gs://attacker-bucket/attacker-prefix"},
    )
    written = _blob_keys(fake_store) - before

    assert written, "the header path wrote no object at all"
    assert all(key.startswith("attacker-prefix/") for key in written), written


def test_e3_13_pins_backend_bucket_prefix_form_fields_build_destination(
    api: ApiClient, fake_store: Any
) -> None:
    """Pins that backend/bucket/prefix form fields build the destination URI client-side (server.py:887-915)."""
    _require_hermetic(api, "inspecting the fake blob store's keys")

    before = _blob_keys(fake_store)
    _upload_single(
        api,
        "routed.csv",
        user="e3-form",
        data={"backend": "gcs", "bucket": "chosen-bucket", "prefix": "chosen-prefix"},
    )
    written = _blob_keys(fake_store) - before

    assert written, "the form-field path wrote no object at all"
    assert all(key.startswith("chosen-prefix/") for key in written), written


def test_e3_13_unknown_backend_rejected_400(api: ApiClient) -> None:
    """An unrecognised `backend` form value is a clean 400 naming the three supported backends."""
    resp = _upload_single(api, "routed.csv", user="e3-backend", data={"backend": "ftp"})
    assert resp.status_code == 400, resp.text
    assert "Unknown backend" in resp.json()["detail"]


def test_e3_13_header_cannot_cross_tenant_boundary(api: ApiClient) -> None:
    """Deployed-only: a caller-supplied X-Storage-URI must not write into another tenant's bucket."""
    requires_deployed(
        "proving a cross-tenant write needs a real storage backend; the hermetic fake "
        "resolves every URI to the same in-memory store"
    )
    resp = _upload_single(
        api,
        "routed.csv",
        user="e3-tenant",
        headers={"X-Storage-URI": "gs://some-other-tenants-bucket/data"},
    )
    assert resp.status_code in (400, 403), resp.text
