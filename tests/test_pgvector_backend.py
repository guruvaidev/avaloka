"""Layer 4 on pgvector (MEMORY_L4_BACKEND=pgvector).

Two kinds of test, in one file:

  * fake-connection tests (always run): selection, graceful absence of the
    extension, the SQL each method sends, the delete contract (raise when the
    database is unreachable), content truncation, identifier safety;
  * real-database tests (``integration``): the backend against a Postgres with
    pgvector. Set ``AVALOKA_TEST_PGVECTOR_URL`` (for example
    ``postgresql://avaloka:<password>@127.0.0.1:55433/avaloka`` from
    ``docker run -p 55433:5432 -e POSTGRES_USER=avaloka -e POSTGRES_PASSWORD=testpw
    pgvector/pgvector:pg16``). Without it they skip; with CI set they FAIL, so a
    pipeline that forgot the database cannot pass on skips.

Each real-database delete test proves the rows are gone with a SELECT, and that
another user's rows are still there.
"""
import os
import uuid

import pytest

from app.services.db import episodic_backend as eb
from app.services.db.episodic_backend import (
    NullEpisodicBackend, get_episodic_backend, reset_episodic_backend,
)
from app.services.db.pgvector_backend import MAX_CONTENT_CHARS, PgVectorEpisodicBackend
from app.services.memory_scope import preference_key, thread_key

DIM = 8


@pytest.fixture(autouse=True)
def _env(monkeypatch):
    for k in ("MEMORY_L4_BACKEND", "MEMORY_L4_PGVECTOR_URL", "MEMORY_L4_TABLE", "MEMORY_L4_VECTOR_DIM",
              "EMBEDDING_TARGET_DIM", "MEMORY_L4_TOP_K"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("POSTGRES_URL", "postgresql://u:p@db.invalid:5432/x")
    reset_episodic_backend()
    yield
    reset_episodic_backend()


# ── fake connection ─────────────────────────────────────────────────────────


class _Cur:
    def __init__(self, conn):
        self.conn = conn

    def execute(self, sql, params=None):
        self.conn.log.append((" ".join(sql.split()), params))
        self.conn.last = self.conn.responder(" ".join(sql.split()), params)
        return self

    def fetchone(self):
        r = self.conn.last
        return (r[0] if r else None)

    def fetchall(self):
        return list(self.conn.last or [])

    @property
    def rowcount(self):
        return self.conn.rowcount


class _Conn:
    def __init__(self, responder, rowcount=0):
        self.responder, self.rowcount, self.log, self.last = responder, rowcount, [], None

    def cursor(self):
        return _Cur(self)

    def execute(self, sql, params=None):
        return _Cur(self).execute(sql, params)

    def transaction(self):
        import contextlib
        return contextlib.nullcontext()

    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def _server(ext_installed=True, ext_available=True, table_dim=DIM, version="0.8.7", create_ok=True):
    def respond(sql, params):
        if "FROM pg_extension" in sql:
            return [(version,)] if ext_installed else None
        if "FROM pg_available_extensions" in sql:
            return [(1,)] if ext_available else None
        if sql.startswith("CREATE EXTENSION"):
            if not create_ok:
                raise RuntimeError("permission denied to create extension \"vector\"")
            return None
        if "atttypmod" in sql:
            return [(table_dim,)]
        return None
    return respond


def _backend(monkeypatch, responder=None, **kw):
    b = PgVectorEpisodicBackend(url="postgresql://u:p@h/db", dim=DIM, **kw)
    conns = []

    def opener():
        c = _Conn(responder or _server())
        conns.append(c)
        return c
    monkeypatch.setattr(b, "_open", opener)
    return b, conns


def test_selected_by_name_and_default_stays_none(monkeypatch):
    assert isinstance(get_episodic_backend(), NullEpisodicBackend)
    reset_episodic_backend()
    monkeypatch.setenv("MEMORY_L4_BACKEND", "pgvector")
    b = get_episodic_backend()
    assert isinstance(b, PgVectorEpisodicBackend) and b.name == "pgvector" and b.enabled
    assert "pgvector" in eb.registered_backends()


def test_the_none_backend_never_imports_the_driver(monkeypatch):
    import sys
    monkeypatch.setitem(sys.modules, "psycopg", None)  # an import of it would now fail
    assert get_episodic_backend().enabled is False


def test_connect_creates_extension_table_and_cosine_hnsw_index(monkeypatch):
    b, conns = _backend(monkeypatch, _server(ext_installed=False))
    assert b.connect() is True
    sql = " | ".join(s for s, _ in conns[0].log)
    assert "CREATE EXTENSION IF NOT EXISTS vector" in sql
    assert f"embedding vector({DIM}) NOT NULL" in sql
    assert "USING hnsw (embedding vector_cosine_ops)" in sql
    assert "CREATE TABLE IF NOT EXISTS" in sql and "CREATE INDEX IF NOT EXISTS" in sql
    assert b.connect() is True and len(conns) == 1  # ready: no second round trip


def test_missing_extension_disables_the_backend_without_raising(monkeypatch, caplog):
    b, _ = _backend(monkeypatch, _server(ext_installed=False, ext_available=False))
    assert b.connect() is False
    assert b.enabled is False
    assert "pgvector extension not available" in b.disabled_reason
    assert "pgvector extension not available" in caplog.text
    # Layer 4 is now a no-op, like "none"
    assert b.insert_insight("k", "text", vector=[1.0] * DIM) is None
    assert b.search_similar_insights("k", query_vector=[1.0] * DIM) == []


def test_extension_present_but_not_creatable_disables_with_the_same_message(monkeypatch):
    b, _ = _backend(monkeypatch, _server(ext_installed=False, create_ok=False))
    assert b.connect() is False and b.enabled is False
    assert "pgvector extension not available" in b.disabled_reason


@pytest.mark.parametrize("url", ["", "sqlite:///x.db"])
def test_no_postgres_url_disables(monkeypatch, url):
    monkeypatch.delenv("POSTGRES_URL", raising=False)
    b = PgVectorEpisodicBackend(url=url, dim=DIM)
    assert b.connect() is False and b.enabled is False and "PostgreSQL URL" in b.disabled_reason


def test_a_table_of_another_dimension_disables_instead_of_corrupting(monkeypatch):
    b, _ = _backend(monkeypatch, _server(table_dim=384))
    assert b.connect() is False and b.enabled is False
    assert "384" in b.disabled_reason and str(DIM) in b.disabled_reason


def test_an_unreachable_database_is_retried_not_disabled(monkeypatch):
    b = PgVectorEpisodicBackend(url="postgresql://u:p@h/db", dim=DIM)
    monkeypatch.setattr(b, "_open", lambda: (_ for _ in ()).throw(OSError("connection refused")))
    assert b.connect() is False and b.enabled is True
    assert b.insert_insight("k", "x", vector=[1.0] * DIM) is None  # best-effort, no raise
    assert b.search_similar_insights("k", query_vector=[1.0] * DIM) == []


def test_a_table_name_is_an_identifier_or_the_backend_is_off():
    b = PgVectorEpisodicBackend(url="postgresql://u:p@h/db", table="x; DROP TABLE users", dim=DIM)
    assert b.connect() is False and b.enabled is False and "identifier" in b.disabled_reason


def test_sqlalchemy_style_urls_are_accepted():
    b = PgVectorEpisodicBackend(url="postgresql+psycopg2://u:p@h/db", dim=DIM)
    assert b._url == "postgresql://u:p@h/db"


def test_vector_dim_comes_from_the_embedding_configuration(monkeypatch):
    assert PgVectorEpisodicBackend(url="postgresql://h/d").vector_dim == 1536
    monkeypatch.setenv("EMBEDDING_TARGET_DIM", "768")
    assert PgVectorEpisodicBackend(url="postgresql://h/d").vector_dim == 768
    monkeypatch.setenv("MEMORY_L4_VECTOR_DIM", "384")
    assert PgVectorEpisodicBackend(url="postgresql://h/d").vector_dim == 384
    monkeypatch.setenv("MEMORY_L4_VECTOR_DIM", "4096")  # pgvector cannot index it
    b = PgVectorEpisodicBackend(url="postgresql://h/d")
    assert b.connect() is False and b.enabled is False


def test_insert_truncates_content_and_scopes_the_row(monkeypatch):
    b, conns = _backend(monkeypatch)
    assert b.connect()
    b.insert_insight("u#thread:t", "x" * 5000, "memory_llm", vector=[0.5] * DIM)
    sql, params = conns[-1].log[-1]
    assert sql.startswith("INSERT INTO l4_episodic_insights")
    assert params[2] == "u#thread:t" and len(params[-1]) == MAX_CONTENT_CHARS == 2000
    assert params[0].startswith("[0.5,") and params[0].count(",") == DIM - 1


def test_search_filters_scope_notebook_and_window_and_orders_by_cosine(monkeypatch):
    b, conns = _backend(monkeypatch, lambda sql, p: [(7, "u#pref", "likes tables", 123, 0.93)]
                        if sql.startswith("SELECT id") else _server()(sql, p))
    assert b.connect()
    rows = b.search_similar_insights("u#pref", query_vector=[1.0] * DIM, top_k=3,
                                     notebook_id="nb", time_range_seconds=60)
    assert rows == [{"id": 7, "session_id": "u#pref", "content": "likes tables",
                     "timestamp": 123, "distance": 0.93}]
    log = [e for e in conns[-1].log if e[0].startswith("SELECT id")][0]
    sql, params = log
    assert "session_id = %s AND notebook_id = %s AND ts >= %s" in sql
    assert "embedding <=> %s::vector" in sql and "LIMIT %s" in sql
    assert params[1:3] == ["u#pref", "nb"] and params[-1] == 3
    assert any("hnsw.iterative_scan" in e[0] for e in conns[-1].log)


def test_search_with_a_zero_query_vector_returns_nothing(monkeypatch):
    b, _ = _backend(monkeypatch)
    assert b.connect()
    assert b.search_similar_insights("k", query_vector=[0.0] * DIM) == []
    assert b.search_similar_insights("k", query_vector=None) == []


@pytest.mark.parametrize("call", [
    lambda b: b.delete_keys(["k"]),
    lambda b: b.delete_thread("u", "t"),
    lambda b: b.delete_user("u", ["legacy"]),
    lambda b: b.delete_by_ids([1, 2], "u"),
])
def test_every_delete_raises_when_the_database_is_unreachable(monkeypatch, call):
    b = PgVectorEpisodicBackend(url="postgresql://u:p@h/db", dim=DIM)
    monkeypatch.setattr(b, "_open", lambda: (_ for _ in ()).throw(OSError("connection refused")))
    with pytest.raises(OSError):
        call(b)


def test_deletes_send_exact_scope_predicates_and_report_rowcount(monkeypatch):
    b, conns = _backend(monkeypatch)
    sent = []

    def opener():
        c = _Conn(lambda s, p: sent.append((s, p)), rowcount=3)
        return c
    monkeypatch.setattr(b, "_open", opener)
    assert b.delete_keys(["a", "b", "a", ""]) == 3
    assert "WHERE session_id = ANY(%s)" in sent[-1][0] and sent[-1][1] == [["a", "b"]]
    assert b.delete_user("u") == 3
    s, p = sent[-1]
    assert "starts_with(session_id, %s)" in s and "LIKE" not in s and p[:2] == ["u", "u#"]
    assert b.delete_by_ids([2, 1, 2], "u") == 3
    s, p = sent[-1]
    assert "id = ANY(%s)" in s and "session_id = %s" in s and p == [[1, 2], "u", "u#"]
    assert b.delete_keys([]) == 0 and b.delete_thread("", "t") == 0 and b.delete_by_ids([], "u") == 0


# ── real Postgres + pgvector ────────────────────────────────────────────────

_URL = os.environ.get("AVALOKA_TEST_PGVECTOR_URL", "")


def _real_db():
    if not _URL:
        if os.environ.get("CI", "").strip().lower() not in ("", "0", "false"):
            pytest.fail("AVALOKA_TEST_PGVECTOR_URL is not set and CI is set: the pgvector tests did not run")
        pytest.skip("AVALOKA_TEST_PGVECTOR_URL not set (needs Postgres with pgvector)")
    try:
        import psycopg
        psycopg.connect(_URL, connect_timeout=3).close()
    except Exception as exc:
        pytest.skip(f"pgvector test database unreachable: {exc}")


@pytest.fixture
def real():
    _real_db()
    table = "l4_t_" + uuid.uuid4().hex[:10]
    b = PgVectorEpisodicBackend(url=_URL, table=table, dim=DIM)
    assert b.connect() is True, b.disabled_reason
    yield b
    import psycopg
    with psycopg.connect(_URL, autocommit=True) as c:
        c.execute(f"DROP TABLE IF EXISTS {table}")


def _vec(i, hot=None):
    v = [0.01] * DIM
    v[(hot if hot is not None else i) % DIM] = 1.0
    return v


def _count(b, where="true", params=()):
    import psycopg
    with psycopg.connect(_URL) as c:
        return c.execute(f"SELECT count(*) FROM {b._table} WHERE {where}", params).fetchone()[0]


@pytest.mark.integration
def test_real_connect_is_idempotent_and_builds_the_hnsw_cosine_index(real):
    import psycopg
    assert PgVectorEpisodicBackend(url=_URL, table=real._table, dim=DIM).connect() is True
    with psycopg.connect(_URL) as c:
        defs = [r[0] for r in c.execute("SELECT indexdef FROM pg_indexes WHERE tablename = %s",
                                        (real._table,)).fetchall()]
    assert any("USING hnsw" in d and "vector_cosine_ops" in d for d in defs), defs


@pytest.mark.integration
def test_real_dimension_mismatch_disables_without_touching_rows(real):
    other = PgVectorEpisodicBackend(url=_URL, table=real._table, dim=DIM + 1)
    assert other.connect() is False and other.enabled is False and str(DIM) in other.disabled_reason


@pytest.mark.integration
def test_real_round_trip_nearest_first_with_cosine_similarity(real):
    k = thread_key("alice", "t1")
    for i in range(5):
        real.insert_insight(k, f"hint {i}", "memory_llm", vector=_vec(i), notebook_id="nb")
    hits = real.search_similar_insights(k, query_vector=_vec(2), top_k=3)
    assert [h["content"] for h in hits][0] == "hint 2" and len(hits) == 3
    sims = [h["distance"] for h in hits]
    assert sims == sorted(sims, reverse=True) and sims[0] == pytest.approx(1.0, abs=1e-6)
    assert set(hits[0]) >= {"id", "session_id", "content", "timestamp", "distance"}
    assert real.search_similar_insights(k, query_vector=_vec(2), notebook_id="other") == []
    assert real.search_similar_insights(k, query_vector=_vec(2), time_range_seconds=-10) == []


@pytest.mark.integration
def test_real_search_is_scoped_to_one_key(real):
    real.insert_insight(thread_key("alice", "t"), "alice thing", vector=_vec(1))
    real.insert_insight(thread_key("bob", "t"), "bob thing", vector=_vec(1))
    got = real.search_similar_insights(thread_key("alice", "t"), query_vector=_vec(1), top_k=10)
    assert [h["content"] for h in got] == ["alice thing"]


@pytest.mark.integration
def test_real_content_is_cut_to_2000_chars(real):
    real.insert_insight("k", "y" * 9000, vector=_vec(0))
    assert real.search_similar_insights("k", query_vector=_vec(0))[0]["content"] == "y" * 2000


@pytest.mark.integration
def test_real_a_sparse_key_among_many_users_still_returns_its_top_k(real):
    """A key with three rows among 3000 of other users' still returns all three.

    Honest limit: on pgvector 0.8.7 the planner answers this with an exact plan
    (it estimates three rows), so this passes with or without
    ``hnsw.iterative_scan``; it guards the behaviour, not that setting. The
    setting matters when the planner picks the HNSW scan for a key that holds a
    few percent of the table, which approximate search would then under-return.
    """
    import psycopg
    with psycopg.connect(_URL, autocommit=True) as c, c.cursor() as cur:
        rnd = ", ".join(["random()"] * DIM)
        cur.execute(f"""INSERT INTO {real._table} (embedding, ts, session_id, content)
                        SELECT ARRAY[{rnd}]::real[]::vector, 0, 'crowd#' || (g % 50), 'noise'
                        FROM generate_series(1, 3000) g""")
        cur.execute(f"ANALYZE {real._table}")
    for i in range(3):
        real.insert_insight("rare#pref", f"mine {i}", vector=_vec(i, hot=4))
    got = real.search_similar_insights("rare#pref", query_vector=[0.5] * DIM, top_k=3)
    assert len(got) == 3 and {h["content"] for h in got} == {"mine 0", "mine 1", "mine 2"}


def _seed_two_users(real):
    a_thread, a_pref, a_t2 = thread_key("alice", "t1"), preference_key("alice"), thread_key("alice", "t2")
    b_thread = thread_key("bob", "t1")
    for key in (a_thread, a_pref, a_t2, b_thread, "alice", "alice-sess"):
        real.insert_insight(key, f"row of {key}", vector=_vec(1))
    return a_thread, a_pref, a_t2, b_thread


@pytest.mark.integration
def test_real_delete_keys_removes_exactly_those_keys(real):
    a_thread, a_pref, _, b_thread = _seed_two_users(real)
    assert real.delete_keys([a_thread, a_pref]) == 2
    assert _count(real, "session_id = ANY(%s)", ([a_thread, a_pref],)) == 0
    assert _count(real, "session_id = %s", (b_thread,)) == 1
    assert _count(real) == 4


@pytest.mark.integration
def test_real_delete_thread_removes_that_thread_only(real):
    a_thread, a_pref, a_t2, b_thread = _seed_two_users(real)
    assert real.delete_thread("alice", "t1") == 1
    assert _count(real, "session_id = %s", (a_thread,)) == 0
    for kept in (a_pref, a_t2, b_thread):
        assert _count(real, "session_id = %s", (kept,)) == 1


@pytest.mark.integration
def test_real_delete_user_removes_the_user_and_legacy_keys_not_another_user(real):
    _seed_two_users(real)
    real.insert_insight("alicia#pref", "a lookalike prefix", vector=_vec(1))
    real.insert_insight("alice_x", "underscore is not a wildcard", vector=_vec(1))
    n = real.delete_user("alice", legacy_keys=["alice-sess"])
    assert n == 5  # bare, thread t1, thread t2, pref, and the legacy session key
    assert _count(real, "session_id = 'alice' OR starts_with(session_id, 'alice#') OR session_id = 'alice-sess'") == 0
    assert _count(real, "session_id = ANY(%s)", (["bob#thread:t1", "alicia#pref", "alice_x"],)) == 3


@pytest.mark.integration
def test_real_delete_by_ids_only_deletes_rows_in_scope(real):
    a_thread, _, _, b_thread = _seed_two_users(real)
    import psycopg
    with psycopg.connect(_URL) as c:
        ids = {k: c.execute(f"SELECT id FROM {real._table} WHERE session_id=%s", (k,)).fetchone()[0]
               for k in (a_thread, b_thread)}
    assert real.delete_by_ids(list(ids.values()), "alice") == 1  # bob's id is ignored
    assert _count(real, "id = %s", (ids[a_thread],)) == 0
    assert _count(real, "id = %s", (ids[b_thread],)) == 1


@pytest.mark.integration
def test_real_deletes_on_a_never_created_table_delete_nothing():
    _real_db()
    b = PgVectorEpisodicBackend(url=_URL, table="l4_never_" + uuid.uuid4().hex[:8], dim=DIM)
    assert b.delete_keys(["x"]) == 0 and b.delete_user("alice") == 0


@pytest.mark.integration
def test_real_deletes_raise_when_the_database_is_down():
    _real_db()
    dead = PgVectorEpisodicBackend(url="postgresql://avaloka:pw@127.0.0.1:1/avaloka", dim=DIM)
    with pytest.raises(Exception):
        dead.delete_user("alice")
