"""
Layer 4 (episodic memory) is a pluggable backend, and the one built in is "none".

Milvus and pymilvus were removed. These tests pin what replaced them:

  * the EpisodicBackend interface and the null backend (every call a no-op);
  * selection by MEMORY_L4_BACKEND, and the one-line warning an operator who
    still sets MILVUS_* gets;
  * the readiness check: "none" is a valid configured state and nothing asks
    for pymilvus or MILVUS_*;
  * the memory plane on the null backend: recall is empty, memory_hints is
    None, the forget flows succeed and say there was nothing to delete.

The degraded-path tests of the plane itself (staged retrieval, thread scope,
top-3) are unchanged apart from the store's name.
"""
import logging
import sys
from unittest.mock import MagicMock

import pytest

from app.services import memory_plane as mp
from app.services.db import episodic_backend as eb
from app.services.db.episodic_backend import (
    EpisodicBackend, NullEpisodicBackend, get_episodic_backend, register_backend,
    registered_backends, reset_episodic_backend,
)
from app.services.memory_plane import MemoryOrchestrator

METHODS = ("connect", "insert_insight", "search_similar_insights", "delete_keys",
           "delete_thread", "delete_user", "delete_by_ids")


@pytest.fixture(autouse=True)
def _fresh_backend(monkeypatch):
    for key in [k for k in __import__("os").environ if k.startswith("MILVUS_")]:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.delenv("MEMORY_L4_BACKEND", raising=False)
    saved = dict(eb._FACTORIES)
    reset_episodic_backend()
    yield
    eb._FACTORIES.clear()
    eb._FACTORIES.update(saved)
    reset_episodic_backend()


# ── the interface and the null backend ──────────────────────────────────────


def test_the_interface_is_the_methods_the_plane_forget_flows_and_recorder_call():
    for name in METHODS:
        assert callable(getattr(EpisodicBackend, name)), name
    assert "vector_dim" in dir(EpisodicBackend) and "enabled" in dir(EpisodicBackend)
    with pytest.raises(TypeError):  # abstract: a backend must provide every method
        EpisodicBackend()


def test_the_null_backend_is_a_no_op_for_every_call():
    b = NullEpisodicBackend()
    assert isinstance(b, EpisodicBackend)
    assert b.enabled is False and b.name == "none"
    assert b.connect() is False
    assert b.insert_insight("k", "text", "memory_llm", vector=[0.1] * 4) is None
    assert b.search_similar_insights("k", query_vector=[0.1] * 4, top_k=5) == []
    assert b.delete_keys(["k"]) == 0
    assert b.delete_thread("u", "t") == 0
    assert b.delete_user("u", ["s"]) == 0
    assert b.delete_by_ids([1, 2], "u") == 0
    assert b.vector_dim == 1536


def test_the_vector_dimension_comes_from_the_environment(monkeypatch):
    monkeypatch.setenv("MEMORY_L4_VECTOR_DIM", "384")
    assert NullEpisodicBackend().vector_dim == 384
    monkeypatch.setenv("MEMORY_L4_VECTOR_DIM", "not-a-number")
    assert NullEpisodicBackend().vector_dim == 1536


# ── selection ────────────────────────────────────────────────────────────────


def test_the_default_backend_is_none():
    assert isinstance(get_episodic_backend(), NullEpisodicBackend)
    assert registered_backends() == ["none", "pgvector"]


def test_a_registered_backend_is_selected_by_name(monkeypatch):
    class Stub(NullEpisodicBackend):
        name, enabled = "stub", True

    register_backend("stub", Stub)
    monkeypatch.setenv("MEMORY_L4_BACKEND", "Stub")
    backend = get_episodic_backend()
    assert isinstance(backend, Stub) and get_episodic_backend() is backend


def test_an_unknown_backend_name_turns_layer_4_off_and_says_so(monkeypatch, caplog):
    monkeypatch.setenv("MEMORY_L4_BACKEND", "milvus")
    with caplog.at_level(logging.WARNING):
        backend = get_episodic_backend()
    assert isinstance(backend, NullEpisodicBackend)
    assert "'milvus' is not a registered backend" in caplog.text


def test_leftover_milvus_settings_get_one_warning_and_are_ignored(monkeypatch, caplog):
    monkeypatch.setenv("MILVUS_HOST", "milvus.internal")
    monkeypatch.setenv("MILVUS_PORT", "19530")
    with caplog.at_level(logging.WARNING):
        backend = get_episodic_backend()
        get_episodic_backend()
    warnings = [r for r in caplog.records if "Milvus support was removed" in r.getMessage()]
    assert len(warnings) == 1, caplog.text
    assert "MILVUS_HOST" in warnings[0].getMessage() and "ignored" in warnings[0].getMessage()
    assert isinstance(backend, NullEpisodicBackend)


def test_no_warning_when_no_milvus_setting_is_present(caplog):
    with caplog.at_level(logging.WARNING):
        get_episodic_backend()
    assert "Milvus" not in caplog.text


# ── readiness ────────────────────────────────────────────────────────────────


def _production_env(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv("REDIS_URL", "redis://redis:6379/0")
    monkeypatch.setenv("CHROMA_STORAGE_PATH", "/data/chroma")
    monkeypatch.setenv("POSTGRES_URL", "postgresql://u:p@db:5432/avaloka")


def _issues(monkeypatch):
    from app.services.memory_runtime import MemoryConfigError, validate_memory_runtime_config
    try:
        validate_memory_runtime_config()
    except MemoryConfigError as exc:
        return str(exc)
    return ""


def test_readiness_asks_for_nothing_milvus_when_the_backend_is_none(monkeypatch):
    _production_env(monkeypatch)
    # pymilvus is not importable: the check must not care.
    monkeypatch.setitem(sys.modules, "pymilvus", None)
    message = _issues(monkeypatch)
    assert "MILVUS" not in message and "pymilvus" not in message and "Layer 4" not in message, message


def test_readiness_rejects_only_a_backend_name_nobody_registered(monkeypatch):
    _production_env(monkeypatch)
    monkeypatch.setenv("MEMORY_L4_BACKEND", "nope")
    assert "MEMORY_L4_BACKEND='nope' is not a registered Layer 4 backend" in _issues(monkeypatch)
    monkeypatch.setenv("MEMORY_L4_BACKEND", "none")
    assert "MEMORY_L4_BACKEND" not in _issues(monkeypatch)


# ── the memory plane on the null backend ─────────────────────────────────────


def _orchestrator(episodic=None) -> MemoryOrchestrator:
    orch = MemoryOrchestrator.__new__(MemoryOrchestrator)
    orch._explicit_llm = None
    orch._init_runtime_state()
    orch.episodic = episodic or NullEpisodicBackend()
    for name in ("redis", "chroma", "postgres"):
        setattr(orch, name, MagicMock(name=name))
        orch._store_ready[name] = True
    orch.postgres.check_artifact_exists.return_value = False
    orch.redis.search_schema_semantically.return_value = None
    orch.redis.get_json.return_value = None
    orch.chroma.get_user_signature.return_value = None
    orch._embed = MagicMock(return_value=[0.0] * 8)
    return orch


def test_the_null_backend_is_never_connected_or_counted_as_a_slow_store():
    orch = _orchestrator()
    assert orch._connect_store("episodic") is False
    ready = orch._connect_all(timeout=1.0)
    assert not ready.get("episodic")
    assert orch._store_ready["episodic"] is False


def test_recall_returns_nothing_and_the_query_is_not_embedded():
    orch = _orchestrator()
    result = orch._retrieve_memory_internal("average fare by borough", session_id="s-none")
    orch._embed.assert_not_called()
    assert not result.get("memory_hints"), result


def test_learned_hints_are_kept_in_session_memory_but_not_sent_to_layer_4():
    spy = MagicMock(wraps=NullEpisodicBackend())
    spy.enabled = False
    orch = _orchestrator(spy)
    assert orch.store_user_preference("I prefer metric units", "s-pref") is True
    orch.wait_for_learning(timeout=5)
    spy.insert_insight.assert_not_called()
    assert "I prefer metric units" in MemoryOrchestrator._session_hints_store["s-pref"]
    MemoryOrchestrator.clear_all_sessions()


def test_forget_flows_succeed_and_say_there_was_nothing_to_delete():
    orch = _orchestrator()
    for result in (
        orch.forget_thread("user-1", "thread-a"),
        orch.forget_user("user-1", ["thread-a"], ["sess-1"]),
        orch.forget_dataset("user-1", "ds-1"),
        orch.forget_items("user-1", episodic_ids=[1, 2]),
    ):
        assert str(result["episodic"]).startswith("skipped: no Layer 4 backend"), result
        assert not any(str(v).startswith("failed") for v in result.values()), result


def test_the_module_level_forget_helper_takes_episodic_ids(monkeypatch):
    orch = _orchestrator()
    monkeypatch.setattr(mp, "_orchestrator", orch)
    assert mp.forget_memory_items("user-1", episodic_ids=[1])["episodic"].startswith("skipped")


def test_an_enabled_backend_is_still_asked_to_delete_and_failures_are_still_reported():
    class Down(NullEpisodicBackend):
        name, enabled = "down", True

        def delete_user(self, scope, legacy_keys=None):
            raise RuntimeError("store unreachable")

    orch = _orchestrator(Down())
    orch._store_ready["episodic"] = True
    assert orch.forget_user("user-1")["episodic"] == "failed: RuntimeError"


# ── the recorder ─────────────────────────────────────────────────────────────


def test_the_recorder_writes_nothing_on_the_null_backend(monkeypatch):
    import app.services.episodic_recorder as recorder
    spy = MagicMock(wraps=NullEpisodicBackend())
    spy.enabled = False
    monkeypatch.setattr(recorder, "get_episodic_backend", lambda: spy)
    recorder._record_impl("sess", "an execution summary")
    spy.insert_insight.assert_not_called()


def test_the_recorder_writes_through_an_enabled_backend(monkeypatch):
    import app.services.episodic_recorder as recorder
    backend = MagicMock(enabled=True, vector_dim=8)
    monkeypatch.setattr(recorder, "get_episodic_backend", lambda: backend)
    monkeypatch.setattr("app.services.embedding_utils.embed_text", lambda t, target_dim: [0.5] * target_dim)
    recorder._record_impl("sess", "summary", notebook_id="nb")
    kwargs = backend.insert_insight.call_args.kwargs
    assert kwargs["session_id"] == "sess" and kwargs["notebook_id"] == "nb"
    assert kwargs["vector"] == [0.5] * 8


def test_no_celery_task_is_queued_when_there_is_no_backend(monkeypatch):
    import app.agents.execution_agent as agent
    queued = MagicMock()
    monkeypatch.setattr("app.services.episodic_recorder.record_execution_episode.delay", queued)
    agent._dispatch_execution_memory_record("sess", "summary")
    queued.assert_not_called()
