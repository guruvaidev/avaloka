# app/services/memory_plane.py
#
# Environment variables consumed here:
#   MEMORY_DEFAULT_STYLE_HINT        – Fallback style hint when LLM/DB unavailable
#                                      (default: "Prefer clean pandas code.")
#   MEMORY_CIRCUIT_BREAKER_TIMEOUT   – Overall ceiling (s) for one retrieval (default: 20.0,
#                                      the value deploy/helm/avaloka/values.yaml ships).
#                                      The stages share 90% of it as a budget, so they
#                                      finish and return what they have before it fires.
#   MEMORY_STAGE_TIMEOUT             – Per-store timeout (s); a slow store is skipped,
#                                      the others are kept (default: 3.0)
#   MEMORY_EMBED_TIMEOUT             – Timeout (s) for embedding the query (default: 4.0)
#   MEMORY_CONNECT_TIMEOUT           – Timeout (s) for opening the four connections (default: 5.0)
#   MEMORY_MCP_SCHEMA_TIMEOUT        – Timeout (s) for the MCP schema hot-load (default: 3.0)
#   MEMORY_WARMUP                    – "0" disables connect + embedding warm-up at import
#                                      (set it in tests; default: on)
#   MEMORY_MCP_FALLBACK_URL          – MCP server URL when active_mcp_servers is empty
#                                      Reads MCP_SERVER_URL first, then this var
#                                      (default: http://localhost:8080/sse)
#   MCP_API_KEY                      – Auth token sent to the MCP server
#   REDIS_SCHEMA_TTL                 – TTL (s) used when hot-loading schema into Redis
#                                      (default: 86400)
#   MEMORY_L4_BACKEND                – Layer 4 episodic store: "none" (default) or a
#                                      backend registered in db/episodic_backend.py
#   MEMORY_L4_TOP_K                  – Episodic memory top-k for similarity search
#                                      (default: 5)
#   MEMORY_BACKGROUND_LEARNING       – "0" turns off the per-turn LLM learner (kill
#                                      switch; retrieval keeps working). Default: on.
#   MEMORY_THREAD_STACK_MB           – Stack size for every thread this module starts
#                                      (default: 32). glibc gives new threads a small
#                                      default stack; the learner thread runs deep
#                                      langchain/groq/torch call chains and was
#                                      segfaulting (exit 139) in Kubernetes.
#   MEMORY_MAX_LEARNERS              – Learner threads allowed at once; a turn that
#                                      finds this many still running skips learning
#                                      (default: 2)
#   MEMORY_HINT_MAX_CHARS            – Longest single hint passed on (default: 600)
#   MEMORY_HINTS_MAX_CHARS           – Total size of the hints handed to the planner
#                                      (default: 6000)
#   MEMORY_SESSION_HINTS_MAX         – Learned hints kept per session (default: 30)
#   MEMORY_PAST_QUERIES_MAX          – Past queries sent to the learner LLM (default: 8)
#   MEMORY_FORGET_LEARNER_WAIT       – Seconds a memory delete waits for running learner
#                                      threads before deleting (default: 10)
#
# Latency design (why a turn used to take 20s here):
#   * All four stores were re-connected on every request -> now once per process.
#   * Every stage shared one 20s breaker, so one hung store discarded everything
#     and the log never said which -> now each stage has its own timeout and is
#     skipped on its own; "[memory] retrieval Xs stages={...}" logs every turn.
#   * LLM extraction + Layer 4/Chroma writes ran inside the request -> now a
#     background thread. This is a contract, not only a speed-up: what the LLM
#     learns from a query reaches the planner on the NEXT turn of that session
#     (as session history), never the turn that produced it. The planner
#     already has the query those hints are derived from.
#   * The query was embedded twice -> once.
#   * MCP schema hot-load ran for CSV uploads (dataset_id = file name, which the
#     MCP server does not know) -> database sources only.





import os
import re
import json
import logging
import threading
import time
from typing import Callable, Dict, Iterable, List, Any, Optional, Tuple
from dotenv import load_dotenv
from cachetools import TTLCache

from app.core.inference import build_chat_model
from langchain_core.messages import SystemMessage, HumanMessage
from app.graph.etl_state import ETLState
from app.services.memory_runtime import validate_memory_runtime_config
from app.services.memory_actions import (
    describes_write_action, drop_write_actions, is_write_action_turn, strip_write_actions,
)
from app.services import memory_scope as scope_rule
from app.core.model_config import resolve as resolve_model
from app.core.model_fallback import attach_fallback  # noqa: F401

logger = logging.getLogger(__name__)

project_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
load_dotenv(os.path.join(project_root, ".env"))

# --- Module-level tuneable constants (all overridable via env) ---
_DEFAULT_STYLE_HINT       = os.environ.get("MEMORY_DEFAULT_STYLE_HINT", "Prefer clean pandas code.")
# Overall ceiling for one retrieval. Each stage also has its own timeout, so a
# slow store is skipped instead of discarding everything.
#
# The stage timeouts add up to more than any ceiling worth having (connect 5.5
# + five store stages at 3.0 + embedding 4.0 + MCP 3.0 = 27.5s), so the stages
# draw on a shared budget -- this ceiling less _BREAKER_HEADROOM -- and a stage
# that would overrun it is cut short or skipped. Retrieval therefore returns
# what it has BEFORE the breaker fires, however many stores hang; the breaker
# is left as the backstop for code that is stuck outside a stage.
#
# 20.0 is the last value backed by a measurement (4.4-5.8s per retrieval on a
# healthy deployment, taken before learning moved off the request path) and is
# what the Helm chart sets. Nobody has measured a retrieval on a real
# deployment since; lower it when someone has.
_CIRCUIT_BREAKER_TIMEOUT  = float(os.environ.get("MEMORY_CIRCUIT_BREAKER_TIMEOUT", "20.0"))
# Share of the ceiling kept back for composing the payload and waking the caller.
_BREAKER_HEADROOM         = 0.1
_STAGE_TIMEOUT            = float(os.environ.get("MEMORY_STAGE_TIMEOUT", "3.0"))
_EMBED_TIMEOUT            = float(os.environ.get("MEMORY_EMBED_TIMEOUT", "4.0"))
_CONNECT_TIMEOUT          = float(os.environ.get("MEMORY_CONNECT_TIMEOUT", "5.0"))
_MCP_SCHEMA_TIMEOUT       = float(os.environ.get("MEMORY_MCP_SCHEMA_TIMEOUT", "3.0"))
# MCP_SERVER_URL is the canonical .env name; MEMORY_MCP_FALLBACK_URL is the override
_MCP_FALLBACK_URL         = (
    os.environ.get("MCP_SERVER_URL")
    or os.environ.get("MEMORY_MCP_FALLBACK_URL")
    or "http://localhost:8080/sse"
)
_REDIS_SCHEMA_TTL         = int(os.environ.get("REDIS_SCHEMA_TTL", "86400"))
_L4_TOP_K                 = int(os.environ.get("MEMORY_L4_TOP_K", "5"))
# Durable context-memory TTL (Redis write-through of session hints/preferences).
# Defaults to the session lifetime (7 days) so a remembered preference lives at
# least as long as the session it belongs to.
_CTX_MEMORY_TTL           = int(os.environ.get("MEMORY_PREFERENCES_TTL_SECONDS", str(7 * 24 * 3600)))

_BACKGROUND_LEARNING      = os.environ.get("MEMORY_BACKGROUND_LEARNING", "1").lower() not in ("0", "false", "no", "off")
_THREAD_STACK_BYTES       = max(0, int(float(os.environ.get("MEMORY_THREAD_STACK_MB", "32")) * 1024 * 1024))
_MAX_LEARNERS             = max(1, int(os.environ.get("MEMORY_MAX_LEARNERS", "2")))
_HINT_MAX_CHARS           = int(os.environ.get("MEMORY_HINT_MAX_CHARS", "600"))
_HINTS_MAX_CHARS          = int(os.environ.get("MEMORY_HINTS_MAX_CHARS", "6000"))
_SESSION_HINTS_MAX        = int(os.environ.get("MEMORY_SESSION_HINTS_MAX", "30"))
_PAST_QUERIES_MAX         = int(os.environ.get("MEMORY_PAST_QUERIES_MAX", "8"))
_PAST_QUERY_MAX_CHARS     = 500
# How long deleting a thread's or user's memory waits for learner threads
# still running, so one cannot write back what was just deleted.
_FORGET_LEARNER_WAIT      = float(os.environ.get("MEMORY_FORGET_LEARNER_WAIT", "10.0"))


# ---------------------------------------------------------------------------
# Thread start with an explicit stack size
# ---------------------------------------------------------------------------
# threading.stack_size() is process-global and read when a thread STARTS, so it
# is set and restored under a lock around start(): only this module's threads
# get the larger stack, and no other code sees the setting change.
_spawn_lock = threading.Lock()


def _spawn(target: Callable[..., Any], name: str, args: Tuple = ()) -> threading.Thread:
    """Start a daemon thread with a stack of MEMORY_THREAD_STACK_MB."""
    thread = threading.Thread(target=target, args=args, name=name, daemon=True)
    with _spawn_lock:
        previous = None
        if _THREAD_STACK_BYTES:
            try:
                previous = threading.stack_size(_THREAD_STACK_BYTES)
            except (ValueError, RuntimeError) as exc:  # platform refuses the size
                logger.debug("[memory] could not set thread stack size: %s", exc)
        try:
            thread.start()
        finally:
            if previous is not None:
                try:
                    threading.stack_size(previous)
                except (ValueError, RuntimeError):
                    pass
    return thread


# One embedding at a time. The sentence-transformers / torch model is shared by
# retrieval, learning and preference writes, which ran concurrently in three
# threads; serialising them costs milliseconds and removes a crash risk.
_embed_lock = threading.Lock()


# ---------------------------------------------------------------------------
# Hint size limits
# ---------------------------------------------------------------------------
# A prior artifact's metadata can hold the whole output file as a base64 data
# URI. It was copied into the "[L3] Prior artifact" hint verbatim, and a
# 55,000-row table made the planner prompt 1.26M tokens (limit 131k): every
# later turn of that chat failed with "temporary problem while planning".
_DATA_URI_RE = re.compile(r"data:[\w/+.-]+;base64,[A-Za-z0-9+/=\s]+")
_BULK_KEYS = {"content", "data", "bytes", "b64", "base64", "rows", "records", "csv", "file_data"}


def _compact_value(value: Any, limit: int = 200) -> str:
    """A short, prompt-safe rendering of one artifact metadata value."""
    if isinstance(value, dict):
        light = {k: v for k, v in value.items() if str(k).lower() not in _BULK_KEYS}
        if not light and value:
            return "<file content omitted>"
        value = light
    elif isinstance(value, (list, tuple)):
        value = list(value)[:3]
    text = _DATA_URI_RE.sub("<file content omitted>", str(value))
    return text if len(text) <= limit else text[:limit] + " …"


def _compact_hint(hint: Any) -> str:
    text = _DATA_URI_RE.sub("<file content omitted>", str(hint))
    if len(text) > _HINT_MAX_CHARS:
        text = text[:_HINT_MAX_CHARS] + " …[truncated]"
    return text


def _compact_hints(hints: Any, total: int = None) -> List[str]:
    """Every hint compacted, duplicates dropped, the list capped in total size.
    Applied to what leaves this module, so hints stored before this fix (in
    Redis or in a thread's state) are cut too."""
    total = _HINTS_MAX_CHARS if total is None else total
    out: List[str] = []
    used = 0
    for hint in hints or []:
        if not hint:
            continue
        text = _compact_hint(hint)
        if text in out:
            continue
        if used + len(text) > total:
            break
        out.append(text)
        used += len(text)
    return out


def _memory_scope(user_id: str, session_id: str) -> str:
    """The key under which cross-session memory is stored and retrieved.

    A returning user gets a new session_id, so anything filed under the old one
    is unreachable no matter how durable the store underneath is. The user is
    the stable identity, and it is the one the user means by "remember this".

    Falls back to session_id when there is no user -- an anonymous session still
    accumulates context for as long as it lasts, which is the old behaviour.
    """
    user_id = (user_id or "").strip()
    if user_id and user_id != "default":
        return user_id
    return session_id


def _thread_scope(state: Optional[Dict], session_id: str) -> str:
    """The thread a turn belongs to. Learned hints, past queries and explicit
    preferences are kept per thread (app/services/memory_scope.py). A caller
    with no thread (CLI, tests, the 1.x routes) is its own thread: the session."""
    thread = str((state or {}).get("thread_id") or "").strip()
    return thread or session_id


_UNKNOWN_DATASETS = ("", "unknown", "unknown_dataset")


def _dataset_scope(state: Optional[Dict], dataset_id: Optional[str]) -> Optional[str]:
    """What identifies "the same dataset" for domain facts, or None when it is
    not known (then no fact crosses threads). A database table is the same
    dataset whichever thread or upload session opened it."""
    state = state or {}
    table = str(state.get("active_db_source_table") or "").strip()
    if table:
        conn = state.get("active_db_customer_id") or state.get("connection_id") or ""
        return f"db:{conn}:{table}"
    for candidate in (state.get("dataset_id"), dataset_id):
        candidate = str(candidate or "").strip()
        if candidate not in _UNKNOWN_DATASETS:
            return candidate
    return None


def _known_columns(state: Optional[Dict]) -> Tuple[str, ...]:
    """The dataset's column names, where the state has them: an item that names
    one is about a question, not a style (memory_scope.classify)."""
    state = state or {}
    cols = state.get("uploaded_csv_columns")
    if isinstance(cols, str):
        try:
            cols = json.loads(cols)
        except ValueError:
            cols = None
    if not isinstance(cols, (list, tuple)):
        schema = state.get("schema")
        cols = list(schema.keys()) if isinstance(schema, dict) else []
    return tuple(str(c) for c in cols if isinstance(c, str) and c)


def _k_ctxmem_hints(session_id: str) -> str:
    return f"ctxmem:{session_id}:hints"


def _k_ctxmem_prefs(session_id: str) -> str:
    return f"ctxmem:{session_id}:prefs"


def _ensure_sse_url(url: str) -> str:
    """
    Normalize an MCP URL to its SSE endpoint.

    MCP_SERVER_URL is the canonical BASE form elsewhere (server.py/settings.py
    append `/call_tool`), but the SSE transport used here needs the `/sse`
    endpoint. Idempotent for URLs that already end in `/sse`.
    """
    if not url:
        return url
    trimmed = url.rstrip("/")
    return trimmed if trimmed.endswith("/sse") else trimmed + "/sse"


def _call_with_timeout(
    fn: Callable[[], Any], timeout: float,
) -> Tuple[bool, Any, Optional[BaseException], threading.Thread]:
    """Run fn() in a daemon thread. Returns (ok, value, error, thread).

    ok=False with error=None means it timed out; the thread is abandoned
    (daemon, so it never blocks the request or process exit) and returned so
    the caller can tell when it has finally let go of the store.
    """
    box: Dict[str, Any] = {}
    done = threading.Event()

    def _worker() -> None:
        try:
            box["value"] = fn()
        except Exception as exc:  # noqa: BLE001
            box["error"] = exc
        finally:
            done.set()

    thread = _spawn(_worker, "memory-stage")
    if not done.wait(timeout):
        return False, None, None, thread
    if "error" in box:
        return False, None, box["error"], thread
    return True, box.get("value"), None, thread


_DB_SOURCE_TYPES = {"database", "db", "sql", "postgres", "postgresql", "mysql",
                    "bigquery", "snowflake", "redshift", "mcp"}


def _is_db_source(state: Dict) -> bool:
    """Only database sources have a schema the MCP server can hot-load.

    For a CSV upload, dataset_id is the file name, which the MCP server does
    not know; the call just waits on the SSE connection.
    """
    if state.get("active_db_customer_id") or state.get("active_db_source_table"):
        return True
    return str(state.get("input_data_type") or "").lower() in _DB_SOURCE_TYPES


_api_key = (
    os.environ.get("GROQ_API_KEY_PLANNING_AGENT")
    or os.environ.get("GROQ_API_KEY_CODING_AGENT")
    or os.environ.get("GROQ_API_KEY")
)

memory_llm = build_chat_model(
    role="planning",
    agent="MEMORY",
    tier="small",
    temperature=0.1,
    groq_model=resolve_model("memory"),
    groq_api_key=_api_key,
)
if memory_llm is None:
    logger.warning("Memory LLM disabled; missing API key.")


class MemoryOrchestrator:
    """
    Orchestrates memory storage and retrieval for the Avaloka ETL workflow
    across four persistent tiers: Redis (L1), ChromaDB (L2), Postgres (L3), and an optional episodic backend (L4, off by default).
    """

    # Simple list of past queries for LLM context, since this doesn't strictly
    # belong in the heavy DBs unless using a formal ConversationBuffer DB.
    _past_queries_store: TTLCache = TTLCache(maxsize=10000, ttl=86400)
    _session_hints_store: TTLCache = TTLCache(maxsize=10000, ttl=86400)
    # Preferences the user EXPLICITLY asked to remember (store_user_preference
    # tool). Kept separately so the top-3 hint contract can reserve slots for
    # them — ordinary hint churn must never evict an explicit preference.
    _session_preferences_store: TTLCache = TTLCache(maxsize=10000, ttl=86400)
    # Two locks, two different things to protect.
    #
    # _store_lock guards the in-process stores above: the planner thread writes
    # preferences while retrieval and background-learning threads read/append
    # hints. Every retrieval of every session takes it, so it is held for
    # memory operations only -- never across a network call.
    _store_lock = threading.Lock()
    # _persist_locks guard the DURABLE copy: one session's read-merge-write
    # against Redis must not interleave with another writer's for that session.
    # They are held across Redis round trips (3s socket timeout each), which is
    # exactly why they are not _store_lock: when the writes ran under that
    # lock, one slow write-through blocked every other session's retrieval for
    # as long as it took (measured: 5.9s behind two 3s writes; 0.03s now).
    # Striped by session so one session's slow write does not queue another's.
    _persist_locks: Tuple[threading.Lock, ...] = tuple(threading.Lock() for _ in range(16))

    # Background-learning threads still running. Learning is off the request
    # path, so "has what that turn taught us landed yet?" needs an answer that
    # is not a guess: see wait_for_learning.
    _learning: set = set()

    # Sessions whose last durable read FAILED (as opposed to finding nothing).
    # While a session is in this set, _persist_session_memory refuses to
    # overwrite Redis until a read succeeds — a transient blip at restart
    # must never let an empty in-process view erase stored preferences.
    _hydration_failed: set = set()

    def __init__(self, llm_client=None):
        self._explicit_llm = llm_client
        validate_memory_runtime_config()

        # Initialize Layer 1-4 Database Clients
        from app.services.db.redis_client import redis_client
        from app.services.db.chroma_client import chroma_client
        from app.services.db.postgres_client import postgres_client
        from app.services.db.episodic_backend import get_episodic_backend

        self.redis = redis_client
        self.chroma = chroma_client
        self.postgres = postgres_client
        self.episodic = get_episodic_backend()

        self._init_runtime_state()

    def _init_runtime_state(self) -> None:
        """All per-instance connection state, and nothing else.

        The one place it is created. Tests that build an orchestrator with
        ``__new__`` (to avoid constructing the four real clients) call this
        rather than copying the fields, so adding one here cannot strand them.
        """
        # Connect once per process, not once per request -- and each store on
        # its own. One store that hangs on connect (a Layer 4 store loading its index)
        # must not block the other three: before, warm-up held a single lock
        # while one store hung, so every request's "connect" stage waited 5s and
        # Redis/Chroma/Postgres were treated as down too.
        self._store_ready: Dict[str, bool] = {n: False for n in self._STORES}
        self._store_locks: Dict[str, threading.Lock] = {n: threading.Lock() for n in self._STORES}
        # Stage name -> the thread a timed-out stage was abandoned in. While it
        # is still alive the stage is skipped, so a hung store holds one thread
        # rather than one more per request, and costs one timeout, not one each.
        self._stage_abandoned: Dict[str, threading.Thread] = {}

    # ------------------------------------------------------------------
    # Connections and warm-up
    # ------------------------------------------------------------------

    _STORES = ("postgres", "redis", "chroma", "episodic")
    # Which store each retrieval stage reads, so a failing stage marks only
    # that store for reconnect. "mcp_schema" is deliberately absent: the MCP
    # server failing says nothing about Redis.
    _STAGE_STORE = {"hydrate": "redis", "artifact": "postgres", "schema_cache": "redis",
                    "signature": "chroma", "episodic": "episodic"}

    def _connect_store(self, name: str) -> bool:
        """Connect one store if needed. Never waits on another thread that is
        already connecting it (e.g. a slow warm-up): returns False instead."""
        if self._store_ready.get(name):
            return True
        if name == "episodic" and not self._episodic_enabled():
            return False
        lock = self._store_locks[name]
        if not lock.acquire(blocking=False):
            return False
        try:
            if self._store_ready.get(name):
                return True
            start = time.monotonic()
            getattr(self, name).connect()
            self._store_ready[name] = True
            logger.info("[memory] connected %s in %.2fs", name, time.monotonic() - start)
            return True
        except Exception as exc:  # noqa: BLE001
            logger.warning("[memory] connecting %s failed: %s", name, exc)
            return False
        finally:
            lock.release()

    def _episodic_enabled(self) -> bool:
        """False when no Layer 4 backend is configured (MEMORY_L4_BACKEND=none):
        the tier is skipped outright, which is a choice, not a store being down."""
        return bool(getattr(self.episodic, "enabled", True))

    def _connect_all(self, timeout: float) -> Dict[str, bool]:
        """Connect every store in parallel, each bounded by `timeout`.
        A store still connecting when the time is up is simply not ready yet."""
        pending = [n for n in self._STORES if not self._store_ready.get(n)
                   and (n != "episodic" or self._episodic_enabled())]
        threads = []
        for name in pending:
            threads.append(_spawn(self._connect_store, f"memory-connect-{name}", (name,)))
        deadline = time.monotonic() + timeout
        for t in threads:
            t.join(max(0.0, deadline - time.monotonic()))
        return dict(self._store_ready)

    def _warm_embedding(self) -> None:
        start = time.monotonic()
        try:
            self._embed("warm up")
            logger.info("[memory] embedding model ready in %.2fs", time.monotonic() - start)
        except Exception as exc:  # noqa: BLE001
            logger.warning("[memory] embedding warm-up failed: %s", exc)

    def warm_up(self) -> None:
        """At startup: load the embedding model and open all four connections,
        each in its own thread, so the first request pays for neither and one
        slow store cannot hold up the rest. Never raises."""
        start = time.monotonic()
        emb = _spawn(self._warm_embedding, "memory-warm-embed")
        ready = self._connect_all(timeout=60.0)
        slow = [n for n, ok in ready.items()
                if not ok and (n != "episodic" or self._episodic_enabled())]
        if slow:
            logger.warning(
                "[memory] warm-up: %s not connected after %.0fs; retrieval will skip "
                "it until it connects", ", ".join(slow), time.monotonic() - start,
            )
        emb.join(60.0)
        logger.info("[memory] warm-up done in %.2fs (ready=%s)", time.monotonic() - start,
                    {n: ok for n, ok in self._store_ready.items()})

    @property
    def llm(self):
        """Dynamically resolve LLM to support Pytest module patching"""
        if self._explicit_llm is not None:
            return self._explicit_llm
        import app.services.memory_plane as mp
        return mp.memory_llm

    @classmethod
    def wait_for_learning(cls, timeout: Optional[float] = None) -> bool:
        """Block until every background-learning thread started so far has
        finished. Returns False only if `timeout` (seconds, overall) ran out.

        Joins the threads themselves, so it returns the moment they are done:
        there is no polling interval and nothing to tune. Anything that must
        observe what a turn learned -- a test, a shutdown that wants the last
        hints written -- waits here instead of sleeping and hoping.
        """
        deadline = None if timeout is None else time.monotonic() + timeout
        while True:
            with cls._store_lock:
                pending = [t for t in cls._learning if t is not threading.current_thread()]
            if not pending:
                return True
            for thread in pending:
                thread.join(None if deadline is None else max(0.0, deadline - time.monotonic()))
                if thread.is_alive():
                    return False

    @classmethod
    def clear_all_sessions(cls):
        """
        TEST-ONLY helper: reset all in-process stores AND the durable
        context-memory copies (every `ctxmem:*` key in Redis — required for
        test isolation now that preferences write through to Redis).

        WARNING: do not point REDIS_URL at a shared/production Redis while
        running the test suite — this wipes all users' remembered
        preferences there. Other live infra data (schema cache, Chroma,
        Postgres, Layer 4) is not affected.
        """
        from app.services.db.redis_client import redis_client
        from app.services.db.chroma_client import chroma_client
        from app.services.db.postgres_client import postgres_client

        if hasattr(redis_client, "_fallback_store"):
            redis_client._fallback_store.clear()
        if hasattr(chroma_client, "_fallback_namespaces"):
            chroma_client._fallback_namespaces.clear()
        if hasattr(postgres_client, "_mock_table"):
            postgres_client._mock_table.clear()
        cls._past_queries_store.clear()
        cls._session_hints_store.clear()
        cls._session_preferences_store.clear()
        cls._hydration_failed.clear()
        # _learning is not cleared: a thread still running is still running.
        # Also drop the durable write-through copies, otherwise hydration
        # would resurrect cleared sessions on the next retrieval.
        try:
            redis_client.delete_prefix("ctxmem:")
        except Exception:
            pass

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _embed(self, text: str) -> Optional[List[float]]:
        """
        Embed text to the Layer 4 vector dimension so L4 inserts/searches run
        against real vectors, not the zero vector (which is degenerate under a
        COSINE index). Returns None on failure so the client keeps its existing
        zero-vector fallback rather than raising inside a memory operation.
        """
        try:
            from app.services.embedding_utils import embed_text
            with _embed_lock:
                return embed_text(text, target_dim=self.episodic.vector_dim)
        except Exception as e:
            logger.warning(f"Memory embedding failed ({e}); Layer 4 op will fall back to zero-vector.")
            return None

    def _extract_context_with_llm(self, query: str, past_queries: List[str]) -> Dict:
        """Uses the LLM to extract context and preferences from queries."""
        if not self.llm:
            return {"new_hints": [], "logic_signature": ""}

        system_prompt = """You are the Memory Context engine for an ETL application.
Analyze the user's current query and compare it to their past queries.
Extract any recurring preferences, business logic rules, or specific dataset contextual facts they seem to care about.
Return your findings strictly as a JSON object with two keys:
{"new_hints": ["string array of discovered facts"], "logic_signature": "a short sentence summarizing technical style preferences"}
If the query is too simple to extract anything meaningful, return {"new_hints": [], "logic_signature": ""}
"""
        # Recent queries only, each cut short: the whole history (including
        # long pasted prompts) went into every call and grew without limit.
        recent = [str(q)[:_PAST_QUERY_MAX_CHARS] for q in (past_queries or [])][-_PAST_QUERIES_MAX:]
        human_prompt = (f"Past Queries: {recent}\n\nCurrent Query: {str(query)[:2000]}"
                        "\n\nExtract memory context as JSON.")

        try:
            response = self.llm.invoke([
                SystemMessage(content=system_prompt),
                HumanMessage(content=human_prompt),
            ])

            content = response.content.strip()
            start_idx = content.find('{')
            end_idx = content.rfind('}')

            if start_idx != -1 and end_idx != -1 and end_idx >= start_idx:
                return json.loads(content[start_idx:end_idx + 1])
            return {}

        except Exception as e:
            logger.error(f"Failed to dynamically extract memory context: {e}")
            return {}

    def _artifact_hint(self, query: str, user_id: str,
                       thread: Optional[str] = None) -> Tuple[bool, Optional[str]]:
        """Layer 3: (prior_artifact_found, hint). Surfaces metadata from prior
        runs so the planner can reuse chart URLs / metrics / outputs.

        Only an artifact this thread produced: the row is keyed by the query
        text, so the same question asked in another thread found that thread's
        output file (memory_scope). Rows record the thread that made them;
        older rows record only the session, which is the thread for callers
        that have no thread id, and is no thread at all otherwise."""
        if not self.postgres.check_artifact_exists(query, user_id):
            return False, None
        prior_meta = self.postgres.get_artifact(query, user_id)
        if not prior_meta:
            return True, None
        if thread is not None and isinstance(prior_meta, dict):
            owner = prior_meta.get("thread_id") or prior_meta.get("session")
            if not owner or str(owner) != thread:
                return False, None
        hint_parts = []
        if prior_meta.get("status"):
            hint_parts.append(f"status={prior_meta['status']}")
        # Chart / visualisation URLs — reuse instead of regenerating
        for url_field in ("chart_url", "chart_urls", "plot_url",
                          "visualization_url", "dashboard_url"):
            val = prior_meta.get(url_field)
            if val:
                hint_parts.append(f"chart_urls={_compact_value(val)}" if isinstance(val, list)
                                  else f"chart_url={_compact_value(val)}")
                break
        # Model / evaluation metrics — skip retraining if acceptable
        for metric_field in ("model_metrics", "metrics", "eval_metrics",
                             "accuracy", "f1_score", "rmse", "mape"):
            val = prior_meta.get(metric_field)
            if val:
                hint_parts.append(f"metrics={_compact_value(val)}")
                break
        # Output artifact path — reuse directly
        for path_field in ("output_path", "output_file", "artifact_path",
                           "file_data", "model_path"):
            val = prior_meta.get(path_field)
            if val:
                # Name/path only: "file_data" can be the whole file as base64.
                hint_parts.append(f"output={_compact_value(val)}")
                break
        if prior_meta.get("session"):
            hint_parts.append(f"session={_compact_value(prior_meta['session'], 80)}")
        if hint_parts:
            return True, ("[L3] Prior artifact — reuse to skip redundant work: "
                          + ", ".join(hint_parts))
        return True, (f"[L3] Prior artifact detected for this query "
                      f"({len(prior_meta)} metadata fields stored).")

    def _hot_load_schema(self, user_id: str, dataset_id: str, state: Dict) -> Optional[str]:
        """Layer 1 cache miss: fetch the schema from MCP (database sources only)."""
        from app.services.mcp_cache_loader import fetch_schema_sync
        active_servers = state.get("active_mcp_servers", [])
        mcp_url = _ensure_sse_url(
            active_servers[0] if active_servers else (
                os.environ.get("MCP_SERVER_URL") or os.environ.get("MCP_URL") or _MCP_FALLBACK_URL
            )
        )
        # Prefer the tenant's own MCP key — the MCP maps key -> customer, so a
        # single global key would return one customer's schema for every tenant.
        api_key = state.get("mcp_api_key") or os.environ.get("MCP_API_KEY", "")
        logger.info(f"Triggering MCP extraction for dataset: {dataset_id} via server: {mcp_url}")
        schema_payload = fetch_schema_sync(mcp_url, api_key, dataset_id)
        if schema_payload and "error" not in schema_payload:
            self.redis.set_schema(user_id, dataset_id, schema_payload, ttl_seconds=_REDIS_SCHEMA_TTL)
            return f"Domain insight (hot-loaded via MCP): {json.dumps(schema_payload)}"
        return None

    def _learn_in_background(self, query: str, past_queries: List[str],
                             session_id: str, memory_scope: str,
                             already_surfaced: Tuple[str, ...] = (),
                             dataset: Optional[str] = None,
                             columns: Tuple[str, ...] = ()) -> None:
        """LLM extraction + Layer 4/Chroma/Redis writes. Never raises.

        Runs off the request path: what is learned here is served from the
        NEXT turn of this thread (`session_id` is the thread scope), as
        session history.

        Each hint and each sentence of the signature is classified as it is
        written (memory_scope.classify) and filed under the key of its scope:
        a preference under the user, a domain fact under the dataset, anything
        else under this thread. Other threads read only the first two.

        `already_surfaced` is what this turn's retrieval returned. A hint the
        LLM merely repeats from it is not added to session history: there it
        would shadow the ranked copy next turn (session history is read first,
        and a duplicate is dropped from its own tier), demoting a
        similarity-ranked insight to the leftover slots.
        """
        start = time.monotonic()
        try:
            extracted = self._extract_context_with_llm(query, past_queries) or {}
            # A write or transfer is never learned as a preference (memory_actions).
            new_hints = [_compact_hint(h.strip()) for h in (extracted.get("new_hints") or [])
                         if isinstance(h, str) and h.strip()
                         and not describes_write_action(h)][:10]
            added = False
            for hint in new_hints:
                with self._store_lock:
                    hints = self._session_hints_store.setdefault(session_id, [])
                    if hint not in hints and hint not in already_surfaced:
                        hints.append(hint)
                        added = True
                    # Learned hints used to accumulate for the life of the
                    # session (7 days in Redis) and every one went to the
                    # planner on every turn. Keep the newest; explicit
                    # preferences live in their own store and are never cut.
                    if len(hints) > _SESSION_HINTS_MAX:
                        prefs = set(self._session_preferences_store.get(session_id, []))
                        old = [h for h in hints[:-_SESSION_HINTS_MAX] if h in prefs]
                        hints[:] = old + hints[-_SESSION_HINTS_MAX:]
                if not self._store_ready.get("episodic"):
                    continue  # Layer 4 off or not connected: keep the hint in session memory only
                key = scope_rule.storage_key(scope_rule.classify(hint, columns),
                                             memory_scope, session_id, dataset)
                try:
                    self.episodic.insert_insight(key, hint, "memory_llm", vector=self._embed(hint))
                except Exception as exc:  # noqa: BLE001
                    logger.warning("[memory] Layer 4 insert failed: %s", exc)
            new_sig = strip_write_actions(extracted.get("logic_signature"))
            if new_sig and self._store_ready.get("chroma"):
                # A signature mixes style ("concise answers") with what this
                # thread asked for ("Return the work_type with ..."): only the
                # style is the user's.
                pref_sig, thread_sig = scope_rule.split_by_kind(new_sig, columns)
                for key, part in ((scope_rule.preference_key(memory_scope), pref_sig),
                                  (scope_rule.thread_key(memory_scope, session_id), thread_sig)):
                    if not part:
                        continue
                    try:
                        self.chroma.update_user_signature(key, part)
                    except Exception as exc:  # noqa: BLE001
                        logger.warning("[memory] signature update failed: %s", exc)
            if added:
                self._persist_session_memory(session_id)
            logger.info("[memory] background learning %.2fs: %d new hints",
                        time.monotonic() - start, len(new_hints))
        except Exception as exc:  # noqa: BLE001
            logger.warning("[memory] background learning failed: %s", exc)
        finally:
            with self._store_lock:
                self._learning.discard(threading.current_thread())

    # ------------------------------------------------------------------
    # Retrieval (read path)
    # ------------------------------------------------------------------

    def _retrieve_memory_internal(self, query: str, session_id: str = "default",
                                  dataset_id: str = "unknown", state: Dict = None) -> Dict:
        """
        Read path only. Each stage has its own timeout: a slow or failing store
        is skipped and logged, and the hints from the other stores are kept.
        Learning (LLM extraction + writes) happens in a background thread.
        """
        if state is None:
            state = {}
        user_id = state.get("user_id", "default")
        # Cross-session tiers (Chroma L2, Layer 4) key off this rather than the
        # session, so a returning user reaches what an earlier session learned.
        memory_scope = _memory_scope(user_id, session_id)
        # ...but only what is not specific to the thread that learned it
        # (memory_scope.py): this thread's own memory, the user's preferences,
        # and facts about this dataset. The in-process stores below are kept
        # per thread; `session_id` names the thread from here on.
        session_id = _thread_scope(state, session_id)
        dataset = _dataset_scope(state, dataset_id)
        columns = _known_columns(state)
        readable = scope_rule.readable_keys(memory_scope, session_id, dataset)
        timings: Dict[str, float] = {}
        t_start = time.monotonic()
        # The stages share one budget that ends before the breaker does, so
        # this returns what it has instead of being discarded by the breaker.
        deadline = t_start + _CIRCUIT_BREAKER_TIMEOUT * (1.0 - _BREAKER_HEADROOM)
        # Stores that answered at least one stage this turn.
        answered: set = set()

        def run(name: str, fn: Callable[[], Any], timeout: float = _STAGE_TIMEOUT,
                default: Any = None) -> Any:
            abandoned = self._stage_abandoned.get(name)
            if abandoned is not None:
                if abandoned.is_alive():
                    logger.warning("[memory] stage %s still hung from an earlier request; skipped", name)
                    timings[f"skip_{name}"] = 0.0
                    return default
                self._stage_abandoned.pop(name, None)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                logger.warning("[memory] stage %s skipped: retrieval budget spent", name)
                timings[f"skip_{name}"] = 0.0
                return default
            stage_start = time.monotonic()
            allowed = min(timeout, remaining)
            done, value, err, thread = _call_with_timeout(fn, allowed)
            timings[name] = round(time.monotonic() - stage_start, 2)
            store = self._STAGE_STORE.get(name)
            if done:
                if store:
                    answered.add(store)
                return value
            if err is None:
                logger.warning("[memory] stage %s timed out after %.1fs; skipped", name, allowed)
                # Not marked for reconnect: a slow answer is not a broken
                # connection, and reconnecting a Layer 4 store may reload its index.
                # "connect" bounds itself (it joins with a timeout), so it is
                # never left running long enough to be worth remembering.
                if name != "connect":
                    self._stage_abandoned[name] = thread
            else:
                logger.warning("[memory] stage %s failed (%s); skipped", name, err)
                # Next request reconnects that store, in case its connection is the problem.
                if store:
                    self._store_ready[store] = False
            return default

        # A connect stage that could not finish says nothing about the stores
        # connected by an earlier request, so fall back to what is known.
        ready = run("connect", lambda: self._connect_all(_CONNECT_TIMEOUT),
                    timeout=_CONNECT_TIMEOUT + 0.5)
        if not isinstance(ready, dict):
            ready = dict(self._store_ready)

        def ok(store: str) -> bool:
            if ready.get(store):
                return True
            timings.setdefault(f"skip_{store}", 0.0)
            return False

        # Restore durable session memory (hints/preferences) after a restart.
        # After "connect", not before it: on the first request of a fresh
        # process nothing is connected yet, and a readiness check made up here
        # skipped the read on exactly the request that needed it.
        if ok("redis"):
            run("hydrate", lambda: self._hydrate_session_memory(session_id))

        # A turn that is part of a transfer or other write is neither learned
        # from nor kept as a past query: the learner must never see a write as
        # something the user prefers (memory_actions).
        write_turn = is_write_action_turn(query, state)
        with self._store_lock:
            past_queries = [q for q in self._past_queries_store.get(session_id, [])
                            if not describes_write_action(q)]
            # Bounded: the list was copied and grown on every turn, forever.
            self._past_queries_store[session_id] = (
                past_queries + ([] if write_turn else [query]))[-_PAST_QUERIES_MAX * 2:]

        with self._store_lock:
            # Learned before this fix, or explicitly asked for: a write is
            # still never served (memory_actions).
            accumulated_hints = drop_write_actions(self._session_hints_store.get(session_id, []))
        # Provenance buckets for the top-3 contract (see _compose_top_hints).
        tiered_hints: Dict[str, List[str]] = {"session": list(accumulated_hints)}

        def _add_hint(tier: str, hint: Optional[str]) -> None:
            if tier != "domain" and describes_write_action(hint):
                return
            if hint and hint not in accumulated_hints:
                accumulated_hints.append(hint)
                tiered_hints.setdefault(tier, []).append(hint)

        logic_sig = _DEFAULT_STYLE_HINT

        # Layer 3: prior artifacts for this exact query.
        found, artifact_hint = (run("artifact", lambda: self._artifact_hint(query, user_id, session_id),
                                    default=(False, None))
                                if ok("postgres") else (False, None))
        prior_artifact_found = bool(found)
        _add_hint("artifact", artifact_hint)

        # Layer 1: the schema of THIS dataset; MCP hot-load only for database
        # sources. The cache holds every dataset the user has opened, and a
        # search across all of them handed one dataset's schema to another's
        # thread, so with no known dataset there is no schema hint.
        known_dataset = dataset_id not in _UNKNOWN_DATASETS
        schema_info = (run("schema_cache", lambda: self.redis.search_schema_semantically(
                           user_id, query, dataset_id=dataset_id))
                       if known_dataset and ok("redis") else None)
        if schema_info:
            _add_hint("domain", f"Domain insight: {schema_info}")
        elif (dataset_id and dataset_id not in ("unknown", "unknown_dataset")
              and _is_db_source(state) and ok("redis")):
            _add_hint("domain", run("mcp_schema",
                                    lambda: self._hot_load_schema(user_id, dataset_id, state),
                                    timeout=_MCP_SCHEMA_TIMEOUT))

        # Layer 2: style signature -- the user's style preferences, then what
        # this thread's own turns added. Signatures stored before the scope
        # rule are keyed by the bare user or session and say nothing about the
        # thread they came from; they are not read (memory_scope.py).
        def _signature():
            parts = [self.chroma.get_user_signature(scope_rule.preference_key(memory_scope)),
                     self.chroma.get_user_signature(scope_rule.thread_key(memory_scope, session_id))]
            # The same style is learned again on many turns; say it once.
            sentences = scope_rule.split_sentences(" ".join(p for p in parts if p))
            return " ".join(dict.fromkeys(sentences)) or None

        user_sig = run("signature", _signature) if ok("chroma") else None
        # The stored signature is merged LLM text; what it says about writes
        # or transfers is dropped, the analysis style it describes is kept.
        user_sig = strip_write_actions(user_sig)
        if user_sig:
            logic_sig = user_sig

        # Layer 4: similar past insights. Embed the query ONCE. The query is
        # embedded raw, so the nearest rows are whatever earlier questions most
        # resembled this one -- across every thread, before the scope rule.
        # Now only the keys this thread may read are searched, each on its own
        # so this thread's hints cannot crowd out a preference: its own, the
        # user's preferences, and facts about this dataset. Rows written before
        # the rule (bare user or session key) are not read.
        query_vec = (run("embed", lambda: self._embed(query), timeout=_EMBED_TIMEOUT)
                     if ok("episodic") else None)

        def _similar():
            rows: List[Any] = []
            for key in readable:
                rows.extend(self.episodic.search_similar_insights(
                    key, query_vector=query_vec, top_k=_L4_TOP_K) or [])
            return rows

        similar_rows = run("episodic", _similar, default=[]) if ok("episodic") else []
        for record in similar_rows or []:
            if isinstance(record, dict):
                _add_hint("similar", record.get("content"))

        # Top-3 contract: explicit preferences hold reserved slots; leftover
        # slots fill by relevance tier (artifact > domain > similar > session).
        top_3_hints = self._compose_top_hints(session_id, tiered_hints)

        # Learning runs after we return; its hints are served from next turn.
        if self.llm and _BACKGROUND_LEARNING and not write_turn:
            with self._store_lock:
                # In place: _learning is the class-level set wait_for_learning reads.
                for finished in [t for t in self._learning if t.ident and not t.is_alive()]:
                    self._learning.discard(finished)
                busy = len(self._learning) >= _MAX_LEARNERS
            if busy:
                # A slow LLM must not pile up one thread per turn.
                logger.info("[memory] background learning skipped: %d learners still running",
                            _MAX_LEARNERS)
            else:
                learner = threading.Thread(
                    target=self._learn_in_background,
                    args=(query, past_queries, session_id, memory_scope,
                          tuple(accumulated_hints), dataset, columns),
                    name="memory-learn", daemon=True,
                )
                # Registered before it starts, so a caller that waits straight
                # after this returns cannot miss it.
                with self._store_lock:
                    self._learning.add(learner)
                with _spawn_lock:
                    previous = None
                    if _THREAD_STACK_BYTES:
                        try:
                            previous = threading.stack_size(_THREAD_STACK_BYTES)
                        except (ValueError, RuntimeError):
                            previous = None
                    try:
                        learner.start()
                    except RuntimeError as exc:  # cannot start a thread: skip learning
                        with self._store_lock:
                            self._learning.discard(learner)
                        logger.warning("[memory] background learning not started: %s", exc)
                    finally:
                        if previous is not None:
                            try:
                                threading.stack_size(previous)
                            except (ValueError, RuntimeError):
                                pass

        logger.info("[memory] retrieval %.2fs stages=%s",
                    time.monotonic() - t_start, timings)

        return {
            # Always empty: hints learned from THIS query are served next turn
            # (see _learn_in_background). Kept so the payload shape is stable.
            "new_hints_this_context": [],
            "accumulated_memory_hints": _compact_hints(accumulated_hints),
            "memory_hints": _compact_hints(top_3_hints),  # Top-3 contract for the planner
            "prior_artifact_found": prior_artifact_found,
            "session_logic_signature": logic_sig,
            # LL-06: False must mean "memory ran", not "memory was skipped".
            # With no store answering, an empty result is not a finding.
            "memory_context_unavailable": not self.llm or not answered,
        }

    # ------------------------------------------------------------------
    # Explicit preferences (write path)
    # ------------------------------------------------------------------

    def store_user_preference(self, preference: str, session_id: str = "default",
                              scope_id: Optional[str] = None,
                              dataset: Optional[str] = None,
                              columns: Tuple[str, ...] = ()) -> bool:
        """
        Persist an explicitly stated user preference (e.g. "The user's favorite
        column is 'reordered'") so future retrievals surface it as a hint.

        Direct write path behind the planner's `store_user_preference` tool —
        requires no LLM and never raises. The preference goes into the session
        stores that retrieval serves from (with reserved top-3 slots); the
        Layer 4 write is best-effort in a background thread so a slow or
        down Layer 4 store can never block the planner turn. Returns True when the
        session-store write succeeded — the tier retrieval actually reads.

        `session_id` is the thread scope. Other threads see the preference only
        if it is one (memory_scope.classify): "remember: Return the work_type
        with ..." is filed under this thread like any task instruction.
        """
        preference = (preference or "").strip()
        if not preference:
            return False

        # Restore any previously persisted memory first so a fresh process
        # can't overwrite durable preferences with a partial list.
        self._hydrate_session_memory(session_id)

        stored = False
        is_new = False
        try:
            with self._store_lock:
                session_hints = self._session_hints_store.setdefault(session_id, [])
                if preference not in session_hints:
                    session_hints.append(preference)
                    is_new = True
                prefs = self._session_preferences_store.setdefault(session_id, [])
                if preference in prefs:
                    prefs.remove(preference)
                prefs.append(preference)  # newest last — wins a reserved slot
            stored = True
        except Exception as e:
            logger.error(f"Failed to store user preference in session store: {e}")

        if stored:
            # Write-through to Redis so the preference survives restarts.
            self._persist_session_memory(session_id)

        if is_new and self._episodic_enabled():
            key = scope_rule.storage_key(scope_rule.classify(preference, columns),
                                         scope_id or session_id, session_id, dataset)
            _spawn(self._persist_preference_to_episodic, "memory-pref-episodic",
                   (key, preference))

        if stored:
            logger.info(f"🧠 AVALOKA CONTEXT MEMORY STORED (session={session_id}): {preference}")
        return stored

    def _persist_preference_to_episodic(self, scope_id: str, preference: str) -> None:
        """Best-effort durable write for an explicit preference. Never raises.

        scope_id is the key from memory_scope.storage_key: a preference is filed
        under the user (it should still hold next time they log in), anything
        else under its thread.
        """
        if not self._episodic_enabled():
            return  # no Layer 4 backend: nothing to embed or write
        try:
            self.episodic.insert_insight(scope_id, preference, "user_explicit", vector=self._embed(preference))
        except Exception as e:
            logger.error(f"Failed to persist user preference to Layer 4: {e}")

    # ------------------------------------------------------------------
    # Deletion (forget)
    # ------------------------------------------------------------------
    # Memory is filed by the keys of memory_scope.py, so deleting it is a key
    # operation in each store: Layer 4 insights and Chroma signatures by key or
    # id, the Redis write-through copy and the in-process stores by thread.
    # Each method returns {store: rows removed, or "failed: <error type>"} and
    # never raises: it runs inside thread and dataset deletion, which must not
    # fail because a memory store is down. A failure is logged with the store
    # named, so it can be retried. Only ids and counts are logged, never text.

    def _forget_in(self, store: str, fn: Callable[[], Any], result: Dict[str, Any]) -> None:
        if store == "episodic" and not self._episodic_enabled():
            result[store] = "skipped: no Layer 4 backend configured"
            logger.info("[memory] forget: no Layer 4 backend configured (MEMORY_L4_BACKEND=none); "
                        "nothing to delete there")
            return
        try:
            if not self._connect_store(store):
                raise RuntimeError(f"{store} is not connected")
            result[store] = fn()
        except Exception as exc:  # noqa: BLE001
            result[store] = f"failed: {type(exc).__name__}"
            logger.warning("[memory] forget: %s not cleared (%s)", store, exc)

    def _forget_threads_local(self, thread_ids: Iterable[str], result: Dict[str, Any]) -> None:
        """Drop these threads' hints, explicit preferences and past queries
        (all keyed by thread): the in-process copy here, which needs no store,
        then the Redis write-through copy. Other API processes keep their own
        in-process copy until it expires (24h); a deleted thread gets no turn
        that could read or write it back."""
        ids = [str(t) for t in thread_ids if t]
        with self._store_lock:
            for tid in ids:
                for store in (self._session_hints_store, self._session_preferences_store,
                              self._past_queries_store):
                    store.pop(tid, None)
                self._hydration_failed.discard(tid)

        def _redis() -> int:
            for tid in ids:
                self.redis.delete_key(_k_ctxmem_hints(tid))
                self.redis.delete_key(_k_ctxmem_prefs(tid))
            return len(ids)

        self._forget_in("redis", _redis, result)

    def forget_thread(self, user_id: str, thread_id: str,
                      session_id: Optional[str] = None) -> Dict[str, Any]:
        """Delete everything one thread learned: its task hints and signature
        parts (Layer 4, Chroma), and its session hints, explicit preferences and
        past queries (Redis, in-process). What it filed as the user's
        preference or a dataset fact is shared with the user's other threads
        and stays until the user or the dataset is deleted."""
        thread_id = str(thread_id or "").strip()
        if not thread_id:
            return {}
        scope = _memory_scope(user_id, session_id or thread_id)
        # A learner still running for this thread would write after the delete.
        self.wait_for_learning(timeout=_FORGET_LEARNER_WAIT)
        result: Dict[str, Any] = {}
        self._forget_in("episodic", lambda: self.episodic.delete_thread(scope, thread_id), result)
        self._forget_in("chroma", lambda: self.chroma.delete_thread(scope, thread_id), result)
        self._forget_threads_local([thread_id], result)
        logger.info("[memory] forgot thread %s: %s", thread_id, result)
        return result

    def forget_user(self, user_id: str, thread_ids: Iterable[str] = (),
                    session_ids: Iterable[str] = ()) -> Dict[str, Any]:
        """Delete all of a user's memory: every Layer 4 insight and Chroma
        signature filed under the user (threads, preferences, dataset facts,
        and rows written before the thread scope under the bare user), rows
        filed under the user's session ids (before user scoping; execution
        insights still are), and the Redis/in-process copies of the given
        threads and sessions."""
        user_id = str(user_id or "").strip()
        if not user_id or user_id == "default":
            return {}
        sessions = [str(s) for s in session_ids if s]
        self.wait_for_learning(timeout=_FORGET_LEARNER_WAIT)
        result: Dict[str, Any] = {}
        self._forget_in("episodic", lambda: self.episodic.delete_user(user_id, sessions), result)
        self._forget_in("chroma", lambda: self.chroma.delete_user(user_id, sessions), result)
        self._forget_threads_local(list(thread_ids) + sessions, result)
        logger.info("[memory] forgot user %s: %s", user_id, result)
        return result

    def forget_dataset(self, user_id: str, dataset_id: str) -> Dict[str, Any]:
        """Delete the facts learned about one of the user's datasets."""
        user_id, dataset_id = str(user_id or "").strip(), str(dataset_id or "").strip()
        if not user_id or user_id == "default" or not dataset_id:
            return {}
        result: Dict[str, Any] = {}
        self._forget_in("episodic", lambda: self.episodic.delete_keys(
            [scope_rule.dataset_key(user_id, dataset_id)]), result)
        logger.info("[memory] forgot dataset %s: %s", dataset_id, result)
        return result

    def forget_items(self, user_id: str, episodic_ids: Iterable[int] = (),
                     chroma_ids: Iterable[str] = ()) -> Dict[str, Any]:
        """Delete single items by id -- only those that belong to the user."""
        user_id = str(user_id or "").strip()
        if not user_id or user_id == "default":
            return {}
        result: Dict[str, Any] = {}
        episodic_ids, chroma_ids = list(episodic_ids), list(chroma_ids)
        if episodic_ids:
            self._forget_in("episodic", lambda: self.episodic.delete_by_ids(episodic_ids, user_id), result)
        if chroma_ids:
            self._forget_in("chroma", lambda: self.chroma.delete_by_ids(chroma_ids, user_id), result)
        logger.info("[memory] forgot items of user %s: %s", user_id, result)
        return result

    # ------------------------------------------------------------------
    # Durable session memory (Redis write-through)
    # ------------------------------------------------------------------

    def _hydrate_session_memory(self, session_id: str) -> None:
        """
        Restore a session's hints/preferences from Redis into the in-process
        stores after a process restart. Each store is hydrated independently.
        In-process entries stay authoritative while they exist. Never raises.
        """
        need_hints = session_id not in self._session_hints_store
        need_prefs = session_id not in self._session_preferences_store
        if not (need_hints or need_prefs):
            return
        try:
            hints = self.redis.get_json(_k_ctxmem_hints(session_id), strict=True) if need_hints else None
            prefs = self.redis.get_json(_k_ctxmem_prefs(session_id), strict=True) if need_prefs else None
        except Exception as e:
            with self._store_lock:
                self._hydration_failed.add(session_id)
            logger.warning(f"Context-memory hydration FAILED for session {session_id} (will not overwrite durable copy): {e}")
            return
        restored = False
        with self._store_lock:
            self._hydration_failed.discard(session_id)
            if need_hints and isinstance(hints, list) and session_id not in self._session_hints_store:
                self._session_hints_store[session_id] = [h for h in hints if isinstance(h, str)]
                restored = True
            if need_prefs and isinstance(prefs, list) and session_id not in self._session_preferences_store:
                self._session_preferences_store[session_id] = [p for p in prefs if isinstance(p, str)]
                restored = True
        if restored:
            logger.info(f"🧠 AVALOKA CONTEXT MEMORY RESTORED from Redis (session={session_id})")

    @staticmethod
    def _merge_durable(durable: Any, current: List[str]) -> List[str]:
        """Durable entries this process does not hold, then its own in order
        (so the newest preference stays last and keeps its reserved slot)."""
        kept = [d for d in durable if isinstance(d, str) and d not in current] \
            if isinstance(durable, list) else []
        return kept + list(current)

    def _persist_session_memory(self, session_id: str) -> None:
        """
        Write-through the session's hints/preferences to Redis. Never raises.

        The durable copy is read first and merged in, so this can only ever
        add to it. The in-process lists are not proof of what Redis holds:
        hydration may have failed, or never run at all (Redis not connected
        when the request arrived, a hydrate stage that timed out), and
        background learning creates its own list either way. If the durable
        copy cannot be read, the write is skipped.

        Read, merge and write happen under this session's persist lock, so two
        writers in this process (the planner storing a preference, background
        learning) cannot both read the old copy and then write over each
        other. _store_lock is held only for the in-memory merge: holding it
        across Redis would stall every retrieval behind one slow write.
        Writers in OTHER processes are not excluded -- that needs an atomic
        operation on the Redis side.
        """
        try:
            with self._persist_locks[hash(session_id) % len(self._persist_locks)]:
                try:
                    durable_hints = self.redis.get_json(_k_ctxmem_hints(session_id), strict=True)
                    durable_prefs = self.redis.get_json(_k_ctxmem_prefs(session_id), strict=True)
                except Exception as e:
                    with self._store_lock:
                        self._hydration_failed.add(session_id)
                    logger.warning(
                        f"Skipping context-memory write-through for session {session_id}: durable copy unreadable ({e})"
                    )
                    return
                with self._store_lock:
                    self._hydration_failed.discard(session_id)
                    hints = self._merge_durable(durable_hints, self._session_hints_store.get(session_id, []))
                    prefs = self._merge_durable(durable_prefs, self._session_preferences_store.get(session_id, []))
                    # What was merged in is served from now on, not just kept.
                    if hints:
                        self._session_hints_store[session_id] = hints
                    if prefs:
                        self._session_preferences_store[session_id] = prefs
                self.redis.set_json(_k_ctxmem_hints(session_id), hints, ttl_seconds=_CTX_MEMORY_TTL)
                self.redis.set_json(_k_ctxmem_prefs(session_id), prefs, ttl_seconds=_CTX_MEMORY_TTL)
        except Exception as e:
            logger.warning(f"Context-memory write-through failed for session {session_id}: {e}")

    # Relevance order for the non-preference top-3 slots. "artifact" (L3 hit
    # for this exact query), "domain" (semantic schema match) and "similar"
    # (vector-ranked Layer 4 results) are query-filtered at their origin.
    # Session history fills last, newest first -- and that is where LLM
    # extractions live: they are learned in the background and appended to the
    # session, so they are unranked and can never evict a tier above. There is
    # no "llm" tier because nothing is extracted on the turn being served.
    _HINT_TIER_ORDER = ("artifact", "domain", "similar")

    def _compose_top_hints(self, session_id: str, hints: Any, limit: int = 3) -> List[str]:
        """
        Top-3 contract with reserved slots: explicit user preferences (newest
        first, up to `limit`) always make the cut; remaining slots are filled
        with the most RELEVANT ordinary hints, not the most recently appended.

        `hints` is either a provenance dict ({tier: [hint, ...]}) — slots fill
        in `_HINT_TIER_ORDER`, leftover slots taking the most recent "session"
        hints — or a flat list, treated entirely as session history.
        """
        tiered = hints if isinstance(hints, dict) else {"session": list(hints)}
        # A preference to write or move data never takes a slot (memory_actions).
        prefs = drop_write_actions(self._session_preferences_store.get(session_id, []))[-limit:]
        slots = limit - len(prefs)
        if slots <= 0:
            return prefs
        fill: List[str] = []
        for tier in self._HINT_TIER_ORDER:
            for hint in tiered.get(tier, ()):
                if hint not in prefs and hint not in fill:
                    fill.append(hint)
        fill = fill[:slots]
        remaining = slots - len(fill)
        if remaining > 0:
            session_pool = [h for h in tiered.get("session", ())
                            if h not in prefs and h not in fill]
            fill.extend(session_pool[-remaining:])
        return fill + prefs

    # ------------------------------------------------------------------
    # Public entry with the overall circuit breaker
    # ------------------------------------------------------------------

    def retrieve_memory(self, query: str, session_id: str = "default",
                        dataset_id: str = "unknown", state: Dict = None) -> Dict:
        """
        Wrap _retrieve_memory_internal in a hard timeout (MEMORY_CIRCUIT_BREAKER_TIMEOUT).
        If it is exceeded, returns a payload flagged unavailable that carries only
        what this process already holds, so LangGraph nodes are never blocked.
        """
        thread = _thread_scope(state, session_id)

        def _fallback() -> Dict:
            """The stores could not be consulted. What this process already
            holds for the thread -- explicit preferences above all -- needs no
            store, so it is still served."""
            held: List[str] = []
            top: List[str] = []
            # Bounded wait: whatever stalled retrieval may be holding this
            # lock, and the breaker must not then stall on it too.
            if self._store_lock.acquire(timeout=0.5):
                try:
                    held = drop_write_actions(self._session_hints_store.get(thread, []))
                    top = self._compose_top_hints(thread, held)
                except Exception as exc:  # noqa: BLE001 - breaker must never raise
                    logger.warning("[memory] could not read in-process memory: %s", exc)
                    held, top = [], []
                finally:
                    self._store_lock.release()
            return {
                "new_hints_this_context": [],
                "accumulated_memory_hints": _compact_hints(held),
                "memory_hints": _compact_hints(top),
                "prior_artifact_found": False,
                "session_logic_signature": _DEFAULT_STYLE_HINT,
                "memory_context_unavailable": True,
            }

        # A daemon thread + Event, deliberately NOT a ThreadPoolExecutor: an
        # executor joins its worker on shutdown, so a hung lookup kept blocking
        # the caller (and process exit). A daemon thread is simply abandoned.
        result_box: Dict[str, Any] = {}
        done = threading.Event()

        def _worker() -> None:
            try:
                result_box["result"] = self._retrieve_memory_internal(query, session_id, dataset_id, state)
            except Exception as exc:  # noqa: BLE001 - breaker must never raise
                result_box["error"] = exc
            finally:
                done.set()

        _spawn(_worker, "memory-retrieval")

        if not done.wait(timeout=_CIRCUIT_BREAKER_TIMEOUT):
            logger.error(
                f"Memory Circuit Breaker: retrieval exceeded {_CIRCUIT_BREAKER_TIMEOUT}s. "
                "Returning in-process memory only. The '[memory] stage ...' warnings "
                "above show which store was slow."
            )
            return _fallback()

        if "error" in result_box:
            logger.error(f"Memory Circuit Breaker (execution error): {result_box['error']}")
            return _fallback()

        result = result_box["result"]

        # Highly visible log for demoing to senior leadership
        hints = result.get("accumulated_memory_hints", [])
        if hints:
            logger.info("==================================================")
            logger.info(f"🧠 AVALOKA CONTEXT MEMORY INJECTED ({len(hints)} items):")
            for h in hints:
                logger.info(f"  -> {_compact_hint(h)[:300]}")
            logger.info("==================================================")

        return result


# Global orchestrator instance for Phase 3 backward compatibility in LangGraph
_orchestrator = MemoryOrchestrator(llm_client=None)

# Open connections and load the embedding model in the background at import,
# so the first user request doesn't pay for them. MEMORY_WARMUP=0 disables
# this (e.g. in tests).
if os.environ.get("MEMORY_WARMUP", "1") != "0":
    _spawn(_orchestrator.warm_up, "memory-warmup")


def retrieve_memory(query: str, state: ETLState) -> Dict:
    """
    Phase 3 entry point: Delegates to the Tiered MemoryOrchestrator.
    Maintains LangGraph node interface contract safely passing global State dicts inside.
    """
    session_id = state.get("session_id", "default")
    # Determine dataset identity if available for Layer 1 lookup
    data_source = state.get("data_source_location", "")
    dataset_id = os.path.basename(data_source) if data_source else "unknown_dataset"

    return _orchestrator.retrieve_memory(query, session_id, dataset_id, state)


def store_user_preference(preference: str, state: ETLState) -> bool:
    """
    Entry point for the planner's `store_user_preference` tool: persists an
    explicitly requested preference for the session found in state. Never raises.
    """
    session_id = (state or {}).get("session_id", "default")
    user_id = (state or {}).get("user_id", "default")
    data_source = (state or {}).get("data_source_location", "")
    return _orchestrator.store_user_preference(
        preference, _thread_scope(state, session_id),
        scope_id=_memory_scope(user_id, session_id),
        dataset=_dataset_scope(state, os.path.basename(data_source) if data_source else None),
        columns=_known_columns(state),
    )


def forget_thread_memory(user_id: str, thread_id: str,
                         session_id: Optional[str] = None) -> Dict[str, Any]:
    """Delete what a thread learned (thread deletion). Never raises."""
    return _orchestrator.forget_thread(user_id, thread_id, session_id)


def forget_user_memory(user_id: str, thread_ids: Iterable[str] = (),
                       session_ids: Iterable[str] = ()) -> Dict[str, Any]:
    """Delete all of a user's memory (account deletion). Never raises."""
    return _orchestrator.forget_user(user_id, thread_ids, session_ids)


def forget_dataset_memory(user_id: str, dataset_id: str) -> Dict[str, Any]:
    """Delete the facts learned about a dataset (dataset deletion). Never raises."""
    return _orchestrator.forget_dataset(user_id, dataset_id)


def forget_memory_items(user_id: str, episodic_ids: Iterable[int] = (),
                        chroma_ids: Iterable[str] = ()) -> Dict[str, Any]:
    """Delete single memory items of a user by id. Never raises."""
    return _orchestrator.forget_items(user_id, episodic_ids, chroma_ids)
