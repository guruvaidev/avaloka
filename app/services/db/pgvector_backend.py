"""
pgvector Layer 4 backend: episodic memory in PostgreSQL (``MEMORY_L4_BACKEND=pgvector``).

Stores the embedded text of Layer 4 (LLM-extracted hints, explicit preferences,
execution summaries) in one table of a Postgres that has the ``vector``
extension, and answers "which past insights resemble this query" with a cosine
nearest-neighbour search. Behaviour follows the Milvus implementation it
replaces: rows are filed under a ``session_id`` key built by ``memory_scope``,
a search reads one key (optionally one notebook, optionally a recent window),
and "distance" is cosine SIMILARITY, nearest (largest) first.

Environment variables:

  MEMORY_L4_PGVECTOR_URL  – postgresql:// URL of the store   (default: POSTGRES_URL)
  MEMORY_L4_TABLE         – table name                       (default: l4_episodic_insights)
  MEMORY_L4_VECTOR_DIM    – embedding dimensionality         (default: EMBEDDING_TARGET_DIM, else 1536)
  MEMORY_L4_TOP_K         – default top-k of a search        (default: 5)
  MEMORY_L4_CONNECT_TIMEOUT – seconds to open a connection   (default: 5)
  MEMORY_L4_DEFAULT_NOTEBOOK / MEMORY_L4_DEFAULT_CELL – notebook_id / cell_id of a row that has none
                                                     (default: default_notebook / default_cell)

Schema (created idempotently by ``connect()``; there is no migration because the
memory plane's Postgres, POSTGRES_URL, is not the database the Supabase
migrations run against)::

    id bigserial PRIMARY KEY, embedding vector(DIM) NOT NULL,
    ts bigint NOT NULL,                -- unix seconds, the "timestamp" of a hit
    created_at timestamptz NOT NULL DEFAULT now(),
    session_id text NOT NULL,          -- the scope key: user, thread, preference, dataset
    notebook_id, agent_role, cell_id, artifact_ref text,
    content text NOT NULL              -- at most MAX_CONTENT_CHARS (2000) characters

The user/org/project/thread scope is not four columns: memory_scope encodes it
into ``session_id`` (``<user>#thread:<id>``, ``<user>#pref``, ...), exactly as
the Milvus rows were filed, so the forget flows keep working on it unchanged.

Index: HNSW with ``vector_cosine_ops`` (m=16, ef_construction=64). HNSW needs no
training pass and no rebuild as rows arrive (IVFFlat needs data first and
degrades until reindexed), and Layer 4 grows a row at a time. ``vector`` indexes
up to 2000 dimensions, so MEMORY_L4_VECTOR_DIM above 2000 is refused. A btree
index on ``session_id`` serves the filtered search and the deletes. On
pgvector >= 0.8 a search turns on ``hnsw.iterative_scan`` so a key with few rows
among many users still returns its top-k (an approximate index filters AFTER it
picks candidates and would otherwise return fewer rows, or none).

Graceful absence: when the ``vector`` extension is not available, the URL is
missing or not PostgreSQL, the database cannot be reached, or an existing table
has another dimension, ``connect()`` logs ONE clear error, returns False and
sets ``enabled`` False, so Layer 4 is a no-op exactly like ``none`` and the app
never crashes. An unreachable database is retried by the next ``connect()``.
Deletes still raise when the database cannot be reached (see episodic_backend).
"""
import logging
import math
import os
import re
import threading
import time
from typing import Any, Dict, List, Optional

from app.services.db.episodic_backend import EpisodicBackend

logger = logging.getLogger(__name__)

MAX_CONTENT_CHARS = 2000
_MAX_VECTOR_DIM = 2000
_DEFAULT_TABLE = "l4_episodic_insights"
_IDENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]{0,62}$")
# Same advisory-lock key for every process that creates the schema, so two pods
# starting together do not race on CREATE TABLE / CREATE INDEX.
_SCHEMA_LOCK = 0x4C34_5047  # "L4PG"


def _env_int(key: str, default: int) -> int:
    try:
        return int(os.environ.get(key, default))
    except (TypeError, ValueError):
        return default


def _normalise_url(url: str) -> str:
    """A libpq URL from a SQLAlchemy-style one (``postgresql+psycopg2://``)."""
    return re.sub(r"^(postgres(?:ql)?)\+\w+://", r"\1://", url.strip())


def _literal(vector: List[float], dim: int) -> str:
    """pgvector text form, padded/trimmed to `dim`, so no client package is needed."""
    vec = [float(x) for x in vector][:dim]
    vec += [0.0] * (dim - len(vec))
    if not all(math.isfinite(x) for x in vec):
        raise ValueError("embedding holds NaN or infinity")
    return "[" + ",".join(repr(x) for x in vec) + "]"


def _version_tuple(v: str):
    return tuple(int(p) for p in re.findall(r"\d+", v or "")[:3])


class PgVectorEpisodicBackend(EpisodicBackend):
    name = "pgvector"

    def __init__(self, url: Optional[str] = None, table: Optional[str] = None,
                 dim: Optional[int] = None):
        self.enabled = True
        self.disabled_reason = ""
        self._url = _normalise_url(
            url or os.environ.get("MEMORY_L4_PGVECTOR_URL") or os.environ.get("POSTGRES_URL") or "")
        self._table = table or os.environ.get("MEMORY_L4_TABLE") or _DEFAULT_TABLE
        self._bad_table = False
        if not _IDENT.match(self._table):  # it is spliced into SQL: identifiers only
            self._table = _DEFAULT_TABLE
            self._bad_table = True
        self._dim = dim or _env_int("MEMORY_L4_VECTOR_DIM", _env_int("EMBEDDING_TARGET_DIM", 1536))
        self._top_k = _env_int("MEMORY_L4_TOP_K", 5)
        self._timeout = _env_int("MEMORY_L4_CONNECT_TIMEOUT", 5)
        self._default_nb = os.environ.get("MEMORY_L4_DEFAULT_NOTEBOOK", "default_notebook")
        self._default_cell = os.environ.get("MEMORY_L4_DEFAULT_CELL", "default_cell")
        self._ready = False
        self._iterative = False
        self._lock = threading.Lock()

    @property
    def vector_dim(self) -> int:
        return self._dim

    # ------------------------------------------------------------------
    # Connection and schema
    # ------------------------------------------------------------------

    def _open(self):
        import psycopg  # noqa: PLC0415 (a dependency already; imported late so 'none' never needs it)
        return psycopg.connect(self._url, autocommit=True, connect_timeout=self._timeout)

    def _disable(self, reason: str) -> bool:
        self.enabled = False
        self.disabled_reason = reason
        self._ready = False
        logger.error("Layer 4 pgvector backend disabled, episodic memory is off: %s", reason)
        return False

    def connect(self) -> bool:
        """Open the database and make sure the extension, table and indexes exist."""
        if self._ready:
            return True
        if not self.enabled:
            return False
        if self._bad_table:
            return self._disable("MEMORY_L4_TABLE is not a plain identifier (letters, digits, underscore)")
        if not self._url.startswith(("postgresql://", "postgres://")):
            return self._disable("no PostgreSQL URL: set MEMORY_L4_PGVECTOR_URL or POSTGRES_URL to a "
                                 "postgresql:// URL (SQLite cannot hold vectors)")
        if not 1 <= self._dim <= _MAX_VECTOR_DIM:
            return self._disable(f"MEMORY_L4_VECTOR_DIM={self._dim} is outside 1..{_MAX_VECTOR_DIM}, "
                                 "the largest dimension pgvector can index")
        with self._lock:
            if self._ready:
                return True
            try:
                with self._open() as conn:
                    return self._ensure_schema(conn)
            except Exception as exc:  # unreachable, bad credentials, ... : transient, retried
                logger.warning("Layer 4 pgvector store not reachable (%s); skipping Layer 4 for now.",
                               type(exc).__name__)
                logger.debug("pgvector connect failed: %s", exc)
                return False

    def _ensure_schema(self, conn) -> bool:
        cur = conn.cursor()
        cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
        row = cur.fetchone()
        if row is None:
            cur.execute("SELECT 1 FROM pg_available_extensions WHERE name = 'vector'")
            if cur.fetchone() is None:
                return self._disable(
                    "pgvector extension not available on this PostgreSQL server (its image or "
                    "package does not ship it; use pgvector/pgvector:pg16, a managed Postgres that "
                    "offers it, or the chart's memory.pgvector.enabled=true)")
            try:
                cur.execute("CREATE EXTENSION IF NOT EXISTS vector")
            except Exception as exc:
                return self._disable(
                    f"pgvector extension not available: CREATE EXTENSION vector failed ({exc}). "
                    "Have a superuser run it once in this database.")
            cur.execute("SELECT extversion FROM pg_extension WHERE extname = 'vector'")
            row = cur.fetchone()
        version = row[0] if row else ""
        self._iterative = _version_tuple(version) >= (0, 8, 0)
        t = self._table
        cur.execute("SELECT pg_advisory_lock(%s)", (_SCHEMA_LOCK,))
        try:
            cur.execute(f"""CREATE TABLE IF NOT EXISTS {t} (
                id           bigserial PRIMARY KEY,
                embedding    vector({self._dim}) NOT NULL,
                ts           bigint NOT NULL,
                created_at   timestamptz NOT NULL DEFAULT now(),
                session_id   text NOT NULL,
                notebook_id  text,
                agent_role   text,
                cell_id      text,
                artifact_ref text,
                content      text NOT NULL)""")
            cur.execute("SELECT a.atttypmod FROM pg_attribute a WHERE a.attrelid = %s::regclass "
                        "AND a.attname = 'embedding'", (t,))
            have = cur.fetchone()
            if have and have[0] != self._dim:
                return self._disable(
                    f"table {t} holds {have[0]}-dimension vectors but the embedding dimension is "
                    f"{self._dim}; re-embed into a new table (MEMORY_L4_TABLE) or set "
                    f"MEMORY_L4_VECTOR_DIM={have[0]}")
            cur.execute(f"CREATE INDEX IF NOT EXISTS {t}_session_idx ON {t} (session_id)")
            cur.execute(f"CREATE INDEX IF NOT EXISTS {t}_embedding_hnsw ON {t} "
                        f"USING hnsw (embedding vector_cosine_ops) WITH (m = 16, ef_construction = 64)")
        finally:
            cur.execute("SELECT pg_advisory_unlock(%s)", (_SCHEMA_LOCK,))
        self._ready = True
        logger.info("Layer 4 pgvector backend ready (table=%s, dim=%d, pgvector %s)", t, self._dim, version)
        return True

    # ------------------------------------------------------------------
    # Insert and search: best-effort, never raise
    # ------------------------------------------------------------------

    def insert_insight(self, session_id, content, agent_role="assistant", vector=None,
                       notebook_id=None, cell_id=None, artifact_ref="none") -> None:
        if not self.enabled or not (self._ready or self.connect()):
            return
        if vector is None:
            logger.debug("No embedding vector supplied to insert_insight; storing a zero vector, "
                         "which cosine search never returns.")
            vector = [0.0] * self._dim
        try:
            with self._open() as conn:
                conn.execute(
                    f"INSERT INTO {self._table} (embedding, ts, session_id, notebook_id, agent_role, "
                    f"cell_id, artifact_ref, content) VALUES (%s::vector, %s, %s, %s, %s, %s, %s, %s)",
                    (_literal(vector, self._dim), int(time.time()), session_id,
                     notebook_id or self._default_nb, agent_role, cell_id or self._default_cell,
                     artifact_ref, (content or "")[:MAX_CONTENT_CHARS]))
        except Exception as exc:
            logger.error("Failed to insert into pgvector Layer 4: %s", exc)

    def search_similar_insights(self, session_id, query_vector=None, top_k=None, notebook_id=None,
                                time_range_seconds=None) -> List[Dict[str, Any]]:
        if not self.enabled or not (self._ready or self.connect()):
            return []
        k = top_k if top_k is not None else self._top_k
        if query_vector is None or not any(query_vector):
            # Cosine against a zero vector is undefined; the Milvus path ranked noise here.
            logger.debug("No usable query vector for Layer 4 search; returning nothing.")
            return []
        where, params = ["session_id = %s"], [session_id]
        if notebook_id:
            where.append("notebook_id = %s")
            params.append(notebook_id)
        if time_range_seconds is not None:
            where.append("ts >= %s")
            params.append(int(time.time()) - int(time_range_seconds))
        q = _literal(query_vector, self._dim)
        # The inner query is the index scan; relaxed iterative scans return rows slightly out
        # of order, so the outer query orders them exactly.
        sql = (f"SELECT id, session_id, content, ts, 1 - dist FROM ("
               f"SELECT id, session_id, content, ts, embedding <=> %s::vector AS dist "
               f"FROM {self._table} WHERE {' AND '.join(where)} "
               f"ORDER BY embedding <=> %s::vector LIMIT %s) s ORDER BY dist, id")
        try:
            with self._open() as conn:
                with conn.transaction():
                    if self._iterative:
                        conn.execute("SET LOCAL hnsw.iterative_scan = relaxed_order")
                    rows = conn.execute(sql, [q, *params, q, int(k)]).fetchall()
        except Exception as exc:
            logger.error("Failed to search pgvector Layer 4: %s", exc)
            return []
        return [{"id": r[0], "session_id": r[1], "content": r[2], "timestamp": r[3],
                 "distance": float(r[4])} for r in rows if r[4] is not None and not math.isnan(r[4])]

    # ------------------------------------------------------------------
    # Bulk helpers for tooling (scripts/l4_reembed_to_pgvector.py); these raise
    # ------------------------------------------------------------------

    def existing_content_hashes(self, session_id: str) -> set:
        """md5 of the content of every row filed under `session_id`."""
        with self._open() as conn:
            rows = conn.execute(f"SELECT md5(content) FROM {self._table} WHERE session_id = %s",
                                (session_id,)).fetchall()
        return {r[0] for r in rows}

    def insert_many(self, rows: List[Dict[str, Any]]) -> int:
        """Insert rows ({session_id, content, vector, ts?, notebook_id?, agent_role?, cell_id?,
        artifact_ref?}) in one transaction, keeping each row's own ``ts`` when given."""
        if not rows:
            return 0
        now = int(time.time())
        params = [(_literal(r["vector"], self._dim), int(r.get("ts") or now), r["session_id"],
                   r.get("notebook_id") or self._default_nb, r.get("agent_role") or "assistant",
                   r.get("cell_id") or self._default_cell, r.get("artifact_ref") or "none",
                   (r["content"] or "")[:MAX_CONTENT_CHARS]) for r in rows]
        with self._open() as conn:
            with conn.transaction():
                conn.cursor().executemany(
                    f"INSERT INTO {self._table} (embedding, ts, session_id, notebook_id, agent_role, "
                    f"cell_id, artifact_ref, content) VALUES (%s::vector, %s, %s, %s, %s, %s, %s, %s)", params)
        return len(params)

    # ------------------------------------------------------------------
    # Deletion: plain SQL, raises when the store cannot be reached
    # ------------------------------------------------------------------

    def _delete(self, where: str, params: list) -> int:
        """DELETE rows matching `where`; the number removed. A missing table means
        nothing was ever stored (0); any other failure, including an unreachable
        database, raises so the caller does not believe the memory is gone."""
        import psycopg.errors  # noqa: PLC0415
        if not self._url:
            raise RuntimeError("pgvector Layer 4 has no database URL; nothing was deleted")
        try:
            with self._open() as conn:
                return conn.execute(f"DELETE FROM {self._table} WHERE {where}", params).rowcount
        except psycopg.errors.UndefinedTable:
            return 0

    def delete_keys(self, keys: List[str]) -> int:
        wanted = sorted({str(k) for k in keys or [] if k})
        if not wanted:
            return 0
        return self._delete("session_id = ANY(%s)", [wanted])

    def delete_thread(self, scope: str, thread_id: str) -> int:
        from app.services.memory_scope import thread_key
        if not scope or not thread_id:
            return 0
        return self.delete_keys([thread_key(scope, thread_id)])

    def delete_user(self, scope: str, legacy_keys: Optional[List[str]] = None) -> int:
        """Every row memory_scope.owns_key says is the user's: the bare scope and
        ``scope#...``. starts_with is exact (no LIKE wildcards in a user id)."""
        from app.services.memory_scope import _SEP
        if not scope:
            return 0
        legacy = sorted({str(k) for k in legacy_keys or [] if k})
        return self._delete("session_id = %s OR starts_with(session_id, %s) OR session_id = ANY(%s)",
                            [scope, f"{scope}{_SEP}", legacy])

    def delete_by_ids(self, ids: List[int], scope: str) -> int:
        from app.services.memory_scope import _SEP
        ids = sorted({int(i) for i in ids or []})
        if not ids or not scope:
            return 0
        return self._delete("id = ANY(%s) AND (session_id = %s OR starts_with(session_id, %s))",
                            [ids, scope, f"{scope}{_SEP}"])

