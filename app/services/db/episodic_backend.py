"""
Episodic memory backend (Layer 4): the interface and its selection.

Layer 4 stores embedded text -- LLM-extracted hints, explicit user preferences
and execution summaries -- and answers "which past insights resemble this
query". The memory plane, the forget/delete flows and the execution recorder
talk to ``EpisodicBackend`` and nothing else, so a vector store is a plug-in:
write a class with these methods, ``register_backend("name", factory)`` it,
select it with ``MEMORY_L4_BACKEND=name``.

Built in: ``none`` (the default). Every call is a clean no-op: recall returns
nothing, so a live analysis comes back with ``memory_hints=None``, and a delete
has nothing to delete. This is what a deployment without a Layer 4 store gets.

``pgvector`` stores Layer 4 in the PostgreSQL the app already uses (see
``pgvector_backend.py``). It is imported only when selected, so ``none`` never
needs a database driver, and it disables itself, leaving Layer 4 a no-op, when
the server has no ``vector`` extension.

Environment variables:

  MEMORY_L4_BACKEND     – backend name                 (default: none)
  MEMORY_L4_VECTOR_DIM  – embedding dimensionality     (default: 1536)

Contract for a real backend
  * ``enabled`` is True; ``connect()`` returns whether the store is reachable and
    may raise; the memory plane bounds it with its own timeout.
  * ``insert_insight`` and ``search_similar_insights`` are best-effort: they log
    and return (``None`` / ``[]``) rather than raise.
  * the ``delete_*`` methods RAISE when the store cannot be reached: a delete
    that silently did nothing would leave customer memory behind while the
    caller believed it gone. Each returns the number of rows removed and
    deletes only rows ``memory_scope.owns_key`` says belong to the scope.
  * rows are filed under ``session_id`` keys built by ``memory_scope``.
"""
import logging
import os
import threading
from abc import ABC, abstractmethod
from typing import Any, Callable, Dict, List, Optional

logger = logging.getLogger(__name__)

DEFAULT_BACKEND = "none"
_DEFAULT_VECTOR_DIM = 1536


def _vector_dim_from_env() -> int:
    try:
        return int(os.environ.get("MEMORY_L4_VECTOR_DIM", _DEFAULT_VECTOR_DIM))
    except (TypeError, ValueError):
        return _DEFAULT_VECTOR_DIM


class EpisodicBackend(ABC):
    """What the memory plane needs from a Layer 4 store."""

    #: Registry name, as selected by MEMORY_L4_BACKEND.
    name: str = ""
    #: False for the no-op backend; the memory plane then skips Layer 4 entirely
    #: (no connect, no query embedding, no write) instead of calling into it.
    enabled: bool = True

    @property
    def vector_dim(self) -> int:
        """Dimension the plane embeds text to before insert or search."""
        return _vector_dim_from_env()

    @abstractmethod
    def connect(self) -> bool: ...

    @abstractmethod
    def insert_insight(self,
                       session_id:   str,
                       content:      str,
                       agent_role:   str         = "assistant",
                       vector:       List[float] = None,
                       notebook_id:  str         = None,
                       cell_id:      str         = None,
                       artifact_ref: str         = "none") -> None: ...

    @abstractmethod
    def search_similar_insights(self,
                                session_id:         str,
                                query_vector:       List[float] = None,
                                top_k:              int         = None,
                                notebook_id:        str         = None,
                                time_range_seconds: int         = None) -> List[Dict[str, Any]]:
        """Rows filed under `session_id`, nearest first, each a dict with at
        least ``content`` (plus ``id``, ``session_id``, ``timestamp``, ``distance``)."""

    @abstractmethod
    def delete_keys(self, keys: List[str]) -> int:
        """Delete every row filed under exactly one of `keys`."""

    @abstractmethod
    def delete_thread(self, scope: str, thread_id: str) -> int:
        """Delete what one thread of this user (scope) learned."""

    @abstractmethod
    def delete_user(self, scope: str, legacy_keys: Optional[List[str]] = None) -> int:
        """Delete every row of this user, plus the exact `legacy_keys`."""

    @abstractmethod
    def delete_by_ids(self, ids: List[int], scope: str) -> int:
        """Delete single rows by id -- only those that belong to `scope`."""


class NullEpisodicBackend(EpisodicBackend):
    """No Layer 4 store: every call is a no-op and nothing is ever remembered."""

    name = "none"
    enabled = False

    def connect(self) -> bool:
        return False

    def insert_insight(self, session_id, content, agent_role="assistant", vector=None,
                       notebook_id=None, cell_id=None, artifact_ref="none") -> None:
        return None

    def search_similar_insights(self, session_id, query_vector=None, top_k=None,
                                notebook_id=None, time_range_seconds=None) -> List[Dict[str, Any]]:
        return []

    def delete_keys(self, keys) -> int:
        return 0

    def delete_thread(self, scope, thread_id) -> int:
        return 0

    def delete_user(self, scope, legacy_keys=None) -> int:
        return 0

    def delete_by_ids(self, ids, scope) -> int:
        return 0


def _pgvector_factory() -> EpisodicBackend:
    from app.services.db.pgvector_backend import PgVectorEpisodicBackend  # noqa: PLC0415
    return PgVectorEpisodicBackend()


_FACTORIES: Dict[str, Callable[[], EpisodicBackend]] = {
    DEFAULT_BACKEND: NullEpisodicBackend,
    "pgvector": _pgvector_factory,
}
_instance: Optional[EpisodicBackend] = None
_lock = threading.Lock()


def register_backend(name: str, factory: Callable[[], EpisodicBackend]) -> None:
    """Make `name` selectable with MEMORY_L4_BACKEND. Replaces an earlier entry."""
    _FACTORIES[name.strip().lower()] = factory


def registered_backends() -> List[str]:
    return sorted(_FACTORIES)


def _warn_ignored_milvus_settings() -> None:
    """Milvus support was removed. An operator who still sets its variables is
    told once, in one line, that they now do nothing."""
    ignored = sorted(k for k in os.environ if k.startswith("MILVUS_") and os.environ[k].strip())
    if ignored:
        logger.warning(
            "Milvus support was removed and %s is ignored; Layer 4 episodic memory is "
            "selected with MEMORY_L4_BACKEND (default 'none').", ", ".join(ignored))


def get_episodic_backend() -> EpisodicBackend:
    """The process-wide Layer 4 backend, built on first use from MEMORY_L4_BACKEND.

    An unknown name is logged and treated as ``none``: a mistyped setting costs
    the optional tier, never the request."""
    global _instance
    with _lock:
        if _instance is None:
            _warn_ignored_milvus_settings()
            name = (os.environ.get("MEMORY_L4_BACKEND") or DEFAULT_BACKEND).strip().lower()
            factory = _FACTORIES.get(name)
            if factory is None:
                logger.warning("MEMORY_L4_BACKEND=%r is not a registered backend (%s); "
                               "Layer 4 episodic memory is off.", name, ", ".join(registered_backends()))
                factory = _FACTORIES[DEFAULT_BACKEND]
            _instance = factory()
        return _instance


def reset_episodic_backend() -> None:
    """Forget the cached backend so the next ``get_episodic_backend`` re-reads the
    environment. For tests and for reconfiguring a live process."""
    global _instance
    with _lock:
        _instance = None
