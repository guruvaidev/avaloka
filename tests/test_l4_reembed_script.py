"""scripts/l4_reembed_to_pgvector.py: JSONL export in, re-embedded pgvector rows out.

Parsing, --dry-run and the unusable-store exit run everywhere. The write path,
idempotence and the kept timestamp need Postgres with pgvector
(AVALOKA_TEST_PGVECTOR_URL, see test_pgvector_backend.py) and are ``integration``.
The embedder is replaced by a deterministic one: what is tested is the script,
not the sentence-transformer.
"""
import importlib.util
import json
import os
import uuid
from pathlib import Path

import pytest

from app.services.memory_scope import thread_key

SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "l4_reembed_to_pgvector.py"
DIM = 8
_URL = os.environ.get("AVALOKA_TEST_PGVECTOR_URL", "")


@pytest.fixture
def script(monkeypatch):
    spec = importlib.util.spec_from_file_location("l4_reembed", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    for k in ("MEMORY_L4_PGVECTOR_URL", "MEMORY_L4_TABLE", "MEMORY_L4_VECTOR_DIM"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("MEMORY_L4_VECTOR_DIM", str(DIM))

    def fake_embed(text, target_dim=None):
        v = [0.01] * (target_dim or DIM)
        v[sum(map(ord, text)) % len(v)] = 1.0
        return v
    import app.services.embedding_utils as eu
    monkeypatch.setattr(eu, "embed_text", fake_embed)
    return mod


def _write(tmp_path, rows):
    p = tmp_path / "export.jsonl"
    p.write_text("\n".join(r if isinstance(r, str) else json.dumps(r) for r in rows) + "\n")
    return str(p)


def test_parsing_accepts_session_id_or_user_and_thread_and_reports_bad_lines(script, tmp_path):
    path = _write(tmp_path, [
        {"session_id": "u#pref", "content": "likes tables", "timestamp": 1700000000, "cell_id": "c1"},
        {"user_id": "alice", "thread_id": "t1", "content": "by thread"},
        {"content": "no key"}, {"session_id": "k"}, "not json", "[1, 2]", "",
    ])
    got = list(script.read_records(path))
    ok = [(n, r) for n, r, p in got if r]
    assert [r["session_id"] for _, r in ok] == ["u#pref", thread_key("alice", "t1")]
    assert ok[0][1]["ts"] == 1700000000 and ok[0][1]["cell_id"] == "c1" and ok[1][1]["ts"] is None
    assert sorted(n for n, r, p in got if r is None) == [3, 4, 5, 6]


def test_dry_run_writes_nothing_and_needs_no_embedding(script, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEMORY_L4_PGVECTOR_URL", "postgresql://u:p@127.0.0.1:1/x")
    import app.services.embedding_utils as eu
    monkeypatch.setattr(eu, "embed_text", lambda *a, **k: pytest.fail("a dry run must not embed"))
    path = _write(tmp_path, [{"session_id": "a", "content": "one"}, {"session_id": "a", "content": "one"},
                             {"session_id": "a", "content": "two"}, "garbage"])
    assert script.main([path, "--dry-run"]) == 1  # the invalid line makes the exit status 1
    out = capsys.readouterr().out
    assert "DRY RUN read=4 invalid=1 duplicate_in_file=1 already_present=0 would_insert=2 failed=0" in out


def test_an_unusable_store_exits_2_and_writes_nothing(script, tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("MEMORY_L4_PGVECTOR_URL", "sqlite:///nope.db")
    assert script.main([_write(tmp_path, [{"session_id": "a", "content": "x"}])]) == 2
    assert "unusable" in capsys.readouterr().err


@pytest.fixture
def real_table(monkeypatch):
    if not _URL:
        if os.environ.get("CI", "").strip().lower() not in ("", "0", "false"):
            pytest.fail("AVALOKA_TEST_PGVECTOR_URL is not set and CI is set")
        pytest.skip("AVALOKA_TEST_PGVECTOR_URL not set")
    table = "l4_s_" + uuid.uuid4().hex[:10]
    monkeypatch.setenv("MEMORY_L4_PGVECTOR_URL", _URL)
    monkeypatch.setenv("MEMORY_L4_TABLE", table)
    yield table
    import psycopg
    with psycopg.connect(_URL, autocommit=True) as c:
        c.execute(f"DROP TABLE IF EXISTS {table}")


def _rows(table):
    import psycopg
    with psycopg.connect(_URL) as c:
        return c.execute(f"SELECT session_id, content, ts, cell_id FROM {table} ORDER BY id").fetchall()


@pytest.mark.integration
def test_real_run_writes_rows_keeps_timestamps_and_is_idempotent(script, tmp_path, real_table, capsys):
    path = _write(tmp_path, [
        {"session_id": "u#pref", "content": "likes tables", "timestamp": 1700000000, "cell_id": "c1"},
        {"user_id": "alice", "thread_id": "t1", "content": "by thread"},
        {"session_id": "u#pref", "content": "likes tables"},   # repeat in the file
        {"content": "invalid"},
    ])
    assert script.main([path, "--batch-size", "1"]) == 1   # 1 invalid line
    assert "read=4 invalid=1 duplicate_in_file=1 already_present=0 inserted=2 failed=0" in capsys.readouterr().out
    rows = _rows(real_table)
    assert [(r[0], r[1]) for r in rows] == [("u#pref", "likes tables"), (thread_key("alice", "t1"), "by thread")]
    assert rows[0][2] == 1700000000 and rows[0][3] == "c1"
    # the same file again: nothing new
    assert script.main([path]) == 1
    assert "already_present=2 inserted=0" in capsys.readouterr().out
    assert len(_rows(real_table)) == 2
    # a dry run now sees them as present
    assert script.main([path, "--dry-run"]) == 1
    assert "already_present=2 would_insert=0" in capsys.readouterr().out
    # and the rows are searchable by the backend with the same embedder
    from app.services.db.pgvector_backend import PgVectorEpisodicBackend
    import app.services.embedding_utils as eu
    b = PgVectorEpisodicBackend(url=_URL, table=real_table, dim=DIM)
    assert b.search_similar_insights("u#pref", query_vector=eu.embed_text("likes tables", target_dim=DIM))[0]["content"] == "likes tables"


@pytest.mark.integration
def test_real_a_row_the_embedder_cannot_embed_is_counted_and_not_written(script, tmp_path, real_table, monkeypatch, capsys):
    import app.services.embedding_utils as eu
    monkeypatch.setattr(eu, "embed_text", lambda text, target_dim=None: [0.0] * target_dim)
    assert script.main([_write(tmp_path, [{"session_id": "a", "content": "x"}])]) == 1
    assert "inserted=0 failed=1" in capsys.readouterr().out
    assert _rows(real_table) == []
