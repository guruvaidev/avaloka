"""The thread registry, inside the API process.

The API used a separate ``langgraph dev`` server for four calls and nothing
else: create a thread id, list threads, delete one, and a health check. The
graph itself has always run in the API. This module answers those four calls
when ``LANGGRAPH_API_URL`` is empty, with the same shapes, so no call site
changes and an operator who runs a server only has to set the URL.

Entries live in the session cache (Redis), so they are shared by every API
replica and survive a restart. Without a cache they live in this process.

As with the server, ``/threads/search`` returns the newest threads of all
users; ``GET /threads`` then keeps the caller's own. ``query`` and
``page_token`` are accepted and ignored.
"""

from __future__ import annotations

import json
import logging
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

import httpx

logger = logging.getLogger("avaloka")

#: Longer than a session lives, so an entry does not vanish before its owner's
#: session does. A thread whose session is gone is not listed anyway.
TTL_SECONDS = 30 * 24 * 3600
INDEX_KEY = "threadreg:index"
_BATCH = 200

_memory: Dict[str, str] = {}


def _key(thread_id: str) -> str:
    return f"threadreg:{thread_id}"


async def _create(cache: Any, body: Dict[str, Any]) -> Dict[str, Any]:
    thread_id = str(uuid.uuid4())
    entry = {
        "thread_id": thread_id,
        "created_at": datetime.now(timezone.utc).isoformat(),
        "metadata": body.get("metadata") or {},
    }
    raw = json.dumps(entry, default=str)
    if cache is None:
        _memory[thread_id] = raw
        return entry
    try:
        await cache.set(_key(thread_id), raw, ex=TTL_SECONDS)
        await cache.sadd(INDEX_KEY, thread_id)
        await cache.expire(INDEX_KEY, TTL_SECONDS)
    except Exception:
        # The id is still good for the conversation; only the listing misses it.
        logger.warning("thread %s was not recorded in the cache", thread_id, exc_info=True)
    return entry


async def _values(cache: Any, ids: List[str]) -> List[Optional[str]]:
    keys = [_key(i) for i in ids]
    # MGET across slots fails on a Redis cluster, so read one at a time there.
    if hasattr(cache, "mget") and getattr(cache, "mode", "single") != "cluster":
        return await cache.mget(keys)
    return [await cache.get(k) for k in keys]


async def _search(cache: Any, body: Dict[str, Any]) -> List[Dict[str, Any]]:
    raws: List[str] = []
    if cache is None:
        raws = list(_memory.values())
    else:
        ids = [i.decode() if isinstance(i, bytes) else str(i) for i in await cache.smembers(INDEX_KEY)]
        for start in range(0, len(ids), _BATCH):
            batch = ids[start:start + _BATCH]
            found = await _values(cache, batch)
            raws.extend(v for v in found if v)
            expired = [i for i, v in zip(batch, found) if not v]
            if expired:
                await cache.srem(INDEX_KEY, *expired)
    entries = [json.loads(r) for r in raws]
    entries.sort(key=lambda e: e["created_at"], reverse=True)
    return entries[: int(body.get("limit") or 10)]


async def _delete(cache: Any, thread_id: str) -> bool:
    if cache is None:
        return _memory.pop(thread_id, None) is not None
    existed = bool(await cache.get(_key(thread_id)))
    await cache.delete(_key(thread_id))
    await cache.srem(INDEX_KEY, thread_id)
    return existed


async def handle(cache: Any, method: str, path: str, body: Optional[Dict[str, Any]] = None) -> httpx.Response:
    """Answer one of the registry calls as the server would have."""
    method = method.upper()
    parts = path.strip("/").split("/")
    try:
        if method == "GET" and parts == ["ok"]:
            return httpx.Response(200, json={"ok": True})
        if method == "POST" and parts == ["threads"]:
            return httpx.Response(200, json=await _create(cache, body or {}))
        if method == "POST" and parts == ["threads", "search"]:
            return httpx.Response(200, json=await _search(cache, body or {}))
        if method == "DELETE" and len(parts) == 2 and parts[0] == "threads":
            return httpx.Response(204 if await _delete(cache, parts[1]) else 404)
    except Exception as e:
        logger.warning("thread registry %s %s failed", method, path, exc_info=True)
        return httpx.Response(503, text=f"thread registry unavailable: {type(e).__name__}")
    return httpx.Response(404, text="not a thread registry route")
