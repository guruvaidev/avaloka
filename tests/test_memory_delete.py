"""
Memory can be deleted: by thread, by user and by id, in Layer 4 (episodic insights)
and Chroma (L2 signatures); deleting a thread, a dataset's threads or an
account removes what they learned (1.6 hotfix, 1.6-CAPABILITY-GAPS item 5a).

Before this, neither client had a delete method and DELETE /threads/{id} left
the thread's memory in place.

Layer 4 runs on an in-memory backend that follows the EpisodicBackend delete
contract. Chroma runs on the real ChromaClientImpl twice: over an in-memory
chromadb collection, and on its in-process fallback store.

Each test asserts on what is left in the stores, so on the code before the fix
it fails on an assertion (a missing method is reported as one too).
"""

import json
import re
import sys
import types
import uuid

import pytest

try:  # pragma: no cover
    import cachetools  # noqa: F401
except ModuleNotFoundError:  # pragma: no cover
    _ct = types.ModuleType("cachetools")

    class _TTLCache(dict):
        def __init__(self, maxsize=None, ttl=None):
            super().__init__()

    _ct.TTLCache = _TTLCache
    sys.modules["cachetools"] = _ct

import app.services.memory_plane as mp
from app.services.db.chroma_client import ChromaClientImpl
from app.services.db.episodic_backend import EpisodicBackend
from app.services.db.redis_client import RedisClientImpl
from app.services.memory_plane import MemoryOrchestrator

try:  # tests/ as a package, or tests/ on sys.path (pytest rootdir insertion)
    from tests.server_harness import (  # noqa: F401  (fixtures are used by name)
        SESSIONS, THREAD_TO_SESSION, client, make_auth_headers, _run,
    )
except ImportError:
    from server_harness import (  # noqa: F401
        SESSIONS, THREAD_TO_SESSION, client, make_auth_headers, _run,
    )

U1 = "user-1"
U2 = "user-2"
# A user whose id is a prefix of U1's, and one that a LIKE "user_1%" pattern
# matches when "_" is a wildcard: neither may lose a row when U1 is deleted.
U1_PREFIX_TWIN = "user-10"
U1_LIKE_TWIN = "userX1"


def _k_thread(user, thread):
    return f"{user}#thread:{thread}"


def _k_pref(user):
    return f"{user}#pref"


def _k_dataset(user, ds):
    return f"{user}#dataset:{ds}"


def _method(obj, name):
    fn = getattr(obj, name, None)
    assert callable(fn), f"{type(obj).__name__} has no {name}(): memory cannot be deleted"
    return fn


# ── Layer 4: an in-memory backend ───────────────────────────────────────────


class InMemoryEpisodic(EpisodicBackend):
    """A Layer 4 backend over a list of rows. Deletes follow the contract in
    episodic_backend.py: only rows memory_scope.owns_key assigns to the scope,
    and a RuntimeError when the store is unreachable."""

    name = "in-memory-test"

    def __init__(self):
        self.rows = []
        self.reachable = True
        self._next_id = 1

    def connect(self):
        return self.reachable

    def insert_insight(self, session_id, content, agent_role="assistant", vector=None,
                       notebook_id=None, cell_id=None, artifact_ref="none"):
        self.rows.append({"id": self._next_id, "session_id": session_id, "content": content})
        self._next_id += 1

    def search_similar_insights(self, session_id, query_vector=None, top_k=None,
                                notebook_id=None, time_range_seconds=None):
        return [dict(r) for r in self.rows if r["session_id"] == session_id][:top_k]

    def _delete(self, keep):
        if not self.reachable:
            raise RuntimeError("Layer 4 store not reachable; nothing was deleted")
        before = len(self.rows)
        self.rows = [r for r in self.rows if not keep(r)]
        return before - len(self.rows)

    def delete_keys(self, keys):
        wanted = {str(k) for k in keys or [] if k}
        return self._delete(lambda r: r["session_id"] in wanted)

    def delete_thread(self, scope, thread_id):
        from app.services.memory_scope import thread_key
        if not scope or not thread_id:
            return 0
        return self.delete_keys([thread_key(scope, thread_id)])

    def delete_user(self, scope, legacy_keys=None):
        from app.services.memory_scope import owns_key
        if not scope:
            return 0
        return (self._delete(lambda r: owns_key(r["session_id"], scope))
                + self.delete_keys(legacy_keys or []))

    def delete_by_ids(self, ids, scope):
        from app.services.memory_scope import owns_key
        wanted = {int(i) for i in ids or []}
        if not wanted or not scope:
            return 0
        return self._delete(lambda r: r["id"] in wanted and owns_key(r["session_id"], scope))


def _episodic():
    return InMemoryEpisodic()


def _episodic_keys(client):
    return sorted(r["session_id"] for r in client.rows)


# ── Chroma: in-memory chromadb and the in-process fallback ──────────────────


def _chroma_inmemory():
    chromadb = pytest.importorskip("chromadb")
    from chromadb.api.types import EmbeddingFunction

    class _ConstantEmbedding(EmbeddingFunction):
        """No model download: every document gets the same small vector."""

        def __init__(self):
            pass

        def __call__(self, input):
            return [[0.1, 0.2, 0.3] for _ in input]

        @staticmethod
        def name():
            return "avaloka-test-constant"

        def get_config(self):
            return {}

        @staticmethod
        def build_from_config(config):
            return _ConstantEmbedding()

    client = ChromaClientImpl()
    client.client = chromadb.EphemeralClient()
    client.collection = client.client.get_or_create_collection(
        name=f"t{uuid.uuid4().hex[:12]}", embedding_function=_ConstantEmbedding())
    client.use_mock = False
    return client


def _chroma_fallback():
    client = ChromaClientImpl()
    client.use_mock = True
    client.collection = None
    return client


@pytest.fixture(params=["chromadb-in-memory", "fallback"])
def chroma(request):
    return _chroma_inmemory() if request.param == "chromadb-in-memory" else _chroma_fallback()


def _seed_chroma(client):
    for key in (_k_thread(U1, "a"), _k_thread(U1, "a"), _k_thread(U1, "b"), _k_pref(U1), U1,
                "sess-u1-legacy", _k_thread(U2, "a"), _k_pref(U2),
                _k_pref(U1_PREFIX_TWIN), _k_thread(U1_LIKE_TWIN, "a")):
        client.update_user_signature(key, f"signature under {key}")


def _chroma_ids(client, key):
    if client.use_mock or not client.collection:
        return list((client._fallback_namespaces.get(key) or {}).get("ids") or [])
    got = client.collection.get(where={"user_id": {"$eq": key}}, include=[])
    return list(got.get("ids") or [])


def test_chroma_delete_by_thread_removes_that_thread_only(chroma):
    _seed_chroma(chroma)
    removed = _method(chroma, "delete_thread")(U1, "a")
    assert chroma.get_user_signature(_k_thread(U1, "a")) is None
    assert removed == 2
    for kept in (_k_thread(U1, "b"), _k_pref(U1), _k_thread(U2, "a")):
        assert chroma.get_user_signature(kept), kept


def test_chroma_delete_by_user_removes_every_signature_of_the_user_and_no_other(chroma):
    _seed_chroma(chroma)
    _method(chroma, "delete_user")(U1, ["sess-u1-legacy"])
    for gone in (_k_thread(U1, "a"), _k_thread(U1, "b"), _k_pref(U1), U1, "sess-u1-legacy"):
        assert chroma.get_user_signature(gone) is None, gone
    for kept in (_k_thread(U2, "a"), _k_pref(U2), _k_pref(U1_PREFIX_TWIN),
                 _k_thread(U1_LIKE_TWIN, "a")):
        assert chroma.get_user_signature(kept), kept


def test_chroma_delete_by_id_removes_only_the_users_own_signatures(chroma):
    _seed_chroma(chroma)
    own = _chroma_ids(chroma, _k_pref(U1))
    other = _chroma_ids(chroma, _k_pref(U2))
    assert own and other, "precondition: seeded signatures have ids"
    removed = _method(chroma, "delete_by_ids")(own + other, U1)
    assert removed == 1
    assert chroma.get_user_signature(_k_pref(U1)) is None
    assert chroma.get_user_signature(_k_pref(U2)), "a signature of another user was deleted by id"


# ── Through the memory plane and the API routes ─────────────────────────────


@pytest.fixture
def stores(monkeypatch):
    """The process-wide orchestrator the routes use, on in-memory stores."""
    episodic, chroma = _episodic(), _chroma_fallback()
    redis = RedisClientImpl()
    redis.use_mock = True
    redis.client = None
    orch = mp._orchestrator
    monkeypatch.setattr(orch, "episodic", episodic)
    monkeypatch.setattr(orch, "chroma", chroma)
    monkeypatch.setattr(orch, "redis", redis)
    for name in ("episodic", "chroma", "redis"):
        monkeypatch.setitem(orch._store_ready, name, True)
    MemoryOrchestrator.clear_all_sessions()
    yield types.SimpleNamespace(episodic=episodic, chroma=chroma, redis=redis, orch=orch)
    MemoryOrchestrator.clear_all_sessions()


def _seed_thread_memory(stores, user, thread, session=None):
    stores.episodic.insert_insight(_k_thread(user, thread), f"task hint of {thread}", "memory_llm")
    stores.chroma.update_user_signature(_k_thread(user, thread), f"Return what {thread} asked")
    stores.redis.set_json(f"ctxmem:{thread}:hints", [f"session hint of {thread}"])
    stores.redis.set_json(f"ctxmem:{thread}:prefs", [f"explicit preference of {thread}"])
    with MemoryOrchestrator._store_lock:
        MemoryOrchestrator._session_hints_store[thread] = [f"session hint of {thread}"]
        MemoryOrchestrator._session_preferences_store[thread] = [f"explicit preference of {thread}"]


def _thread_memory_left(stores, user, thread):
    left = []
    if _k_thread(user, thread) in _episodic_keys(stores.episodic):
        left.append("episodic")
    if stores.chroma.get_user_signature(_k_thread(user, thread)):
        left.append("chroma")
    if stores.redis.get_json(f"ctxmem:{thread}:hints") or stores.redis.get_json(f"ctxmem:{thread}:prefs"):
        left.append("redis")
    if (MemoryOrchestrator._session_hints_store.get(thread)
            or MemoryOrchestrator._session_preferences_store.get(thread)):
        left.append("in-process")
    return left


def test_deleting_a_thread_deletes_its_memory(client, stores):
    SESSIONS["sid-1"] = {"user_id": U1, "dataset_id": "ds-1"}
    THREAD_TO_SESSION["thread-a"] = "sid-1"
    THREAD_TO_SESSION["thread-b"] = "sid-1"
    _seed_thread_memory(stores, U1, "thread-a")
    _seed_thread_memory(stores, U1, "thread-b")
    stores.episodic.insert_insight(_k_pref(U1), "User prefers metric units", "memory_llm")

    resp = client.delete("/threads/thread-a", headers=make_auth_headers(U1))
    assert resp.status_code == 204, resp.text

    assert _thread_memory_left(stores, U1, "thread-a") == [], "the deleted thread's memory is still stored"
    # The user's other thread and their general preferences stay.
    assert _thread_memory_left(stores, U1, "thread-b") == ["episodic", "chroma", "redis", "in-process"]
    assert _k_pref(U1) in _episodic_keys(stores.episodic)


def test_deleting_a_dataset_deletes_the_memory_of_its_threads_and_its_facts(client, stores):
    SESSIONS["sid-1"] = {"user_id": U1, "dataset_id": "ds-1"}
    import app.services.session_service as session_service
    # The route reads the session blobs from the cache, not the session fakes.
    _run(session_service.cache.set("sess:sid-1", json.dumps(SESSIONS["sid-1"])))
    _run(session_service.cache.sadd(f"user:{U1}:sids", "sid-1"))
    _run(session_service.cache.sadd("sess:sid-1:threads", "thread-a"))
    _seed_thread_memory(stores, U1, "thread-a")
    stores.episodic.insert_insight(_k_dataset(U1, "ds-1"), "Column 'stroke' is 1 when ...", "memory_llm")
    stores.episodic.insert_insight(_k_dataset(U1, "ds-2"), "Column 'ward' is ...", "memory_llm")

    resp = client.delete("/datasets/ds-1", headers=make_auth_headers(U1))
    assert resp.status_code == 204, resp.text

    assert _thread_memory_left(stores, U1, "thread-a") == []
    keys = _episodic_keys(stores.episodic)
    assert _k_dataset(U1, "ds-1") not in keys, "the deleted dataset's learned facts are still stored"
    assert _k_dataset(U1, "ds-2") in keys


def test_deleting_an_account_deletes_all_of_its_memory(client, stores):
    import app.api.server as server
    import app.services.session_service as session_service

    forget = _method(server, "forget_account_memory")
    _run(session_service.cache.sadd(f"user:{U1}:sids", "sid-1"))
    _run(session_service.cache.sadd("sess:sid-1:threads", "thread-a"))
    _seed_thread_memory(stores, U1, "thread-a")
    _seed_thread_memory(stores, U2, "thread-z")
    for key in (_k_pref(U1), _k_dataset(U1, "ds-1"), U1, "sid-1"):
        stores.episodic.insert_insight(key, f"insight under {key}", "memory_llm")
    stores.chroma.update_user_signature(U1, "pre-fix signature of user 1")
    stores.chroma.update_user_signature(_k_pref(U1), "User prefers concise answers")
    stores.episodic.insert_insight(_k_pref(U2), "user 2 preference", "memory_llm")

    result = _run(forget(U1))

    assert _thread_memory_left(stores, U1, "thread-a") == []
    keys = _episodic_keys(stores.episodic)
    assert not [k for k in keys if k in (U1, "sid-1") or k.startswith(U1 + "#")], keys
    assert stores.chroma.get_user_signature(U1) is None
    assert stores.chroma.get_user_signature(_k_pref(U1)) is None
    # Nobody else's memory goes.
    assert _thread_memory_left(stores, U2, "thread-z") == ["episodic", "chroma", "redis", "in-process"]
    assert _k_pref(U2) in keys
    assert not any(str(v).startswith("failed") for v in result.values()), result


def test_a_store_that_is_down_does_not_fail_the_thread_delete(client, stores, monkeypatch):
    SESSIONS["sid-1"] = {"user_id": U1}
    THREAD_TO_SESSION["thread-a"] = "sid-1"
    _seed_thread_memory(stores, U1, "thread-a")
    stores.episodic.reachable = False  # Layer 4 store unreachable

    resp = client.delete("/threads/thread-a", headers=make_auth_headers(U1))
    assert resp.status_code == 204
    # What could be deleted was; Layer 4 reports that it was not.
    assert stores.chroma.get_user_signature(_k_thread(U1, "thread-a")) is None
    assert stores.redis.get_json("ctxmem:thread-a:hints") is None
    assert not MemoryOrchestrator._session_hints_store.get("thread-a")
    result = stores.orch.forget_thread(U1, "thread-a", "sid-1")
    assert str(result.get("episodic", "")).startswith("failed"), result
    stores.episodic.reachable = True
    assert _k_thread(U1, "thread-a") in _episodic_keys(stores.episodic)
