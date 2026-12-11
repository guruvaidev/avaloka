"""The in-API thread registry (app/api/thread_registry.py)."""

from __future__ import annotations

import asyncio

import pytest

from app.api import thread_registry as registry
from app.api import server

try:
    from tests.server_harness import (  # noqa: F401  (fixtures are used by name)
        FakeCache, client, make_auth_headers, _do_upload,
    )
except ImportError:
    from server_harness import FakeCache, client, make_auth_headers, _do_upload  # noqa: F401

#: Captured before the ``client`` fixture swaps in its fakes.
REAL_LG_REQUEST, REAL_LG_JSON = server.lg_request, server.lg_json


def run(coro):
    return asyncio.run(coro)


def call(cache, method, path, body=None):
    return run(registry.handle(cache, method, path, body))


@pytest.fixture(params=["cache", "no-cache"])
def cache(request, monkeypatch):
    monkeypatch.setattr(registry, "_memory", {})
    return FakeCache() if request.param == "cache" else None


def test_create_search_delete(cache):
    first = call(cache, "POST", "/threads", {"metadata": {"n": 1}}).json()
    second = call(cache, "POST", "/threads", {"metadata": {"n": 2}}).json()
    assert first["thread_id"] != second["thread_id"]

    found = call(cache, "POST", "/threads/search", {"limit": 10}).json()
    assert [t["metadata"]["n"] for t in found] == [2, 1], "newest first"
    assert len(call(cache, "POST", "/threads/search", {"limit": 1}).json()) == 1

    assert call(cache, "DELETE", f"/threads/{first['thread_id']}").status_code == 204
    assert call(cache, "DELETE", f"/threads/{first['thread_id']}").status_code == 404
    left = call(cache, "POST", "/threads/search", {"limit": 10}).json()
    assert [t["thread_id"] for t in left] == [second["thread_id"]]


def test_expired_entries_leave_the_index():
    cache = FakeCache()
    tid = call(cache, "POST", "/threads", {}).json()["thread_id"]
    run(cache.delete(f"threadreg:{tid}"))  # what a TTL expiry leaves behind
    assert call(cache, "POST", "/threads/search", {}).json() == []
    assert list(run(cache.smembers(registry.INDEX_KEY))) == []


def test_a_broken_cache_still_creates_and_says_so_on_search():
    class Broken(FakeCache):
        async def set(self, *a, **k):
            raise ConnectionError("down")

        async def smembers(self, key):
            raise ConnectionError("down")

    assert call(Broken(), "POST", "/threads", {}).json()["thread_id"]
    assert call(Broken(), "POST", "/threads/search", {}).status_code == 503


def test_only_the_registry_routes_are_answered(cache):
    assert call(cache, "GET", "/ok").json() == {"ok": True}
    assert call(cache, "POST", "/runs", {}).status_code == 404


def test_api_thread_routes_work_with_no_server(client, monkeypatch):
    """The real lg_request, no LANGGRAPH_API_URL: nothing listens anywhere."""
    monkeypatch.setattr(server, "LANGGRAPH_API_URL", "")
    monkeypatch.setattr(server, "lg_request", REAL_LG_REQUEST)
    monkeypatch.setattr(server, "lg_json", REAL_LG_JSON)

    health = client.get("/health").json()
    assert health["upstream_reachable"] is True
    assert health["langgraph_url"] == "in-process"

    mine = _do_upload(client, user_id="reg-a")["thread_id"]
    theirs = _do_upload(client, user_id="reg-b")["thread_id"]
    assert mine and theirs and mine != theirs

    listed = client.get("/threads", headers=make_auth_headers("reg-a"))
    assert listed.status_code == 200, listed.text
    ids = {t["thread_id"] for t in listed.json()}
    assert mine in ids and theirs not in ids

    gone = client.delete(f"/threads/{mine}", headers=make_auth_headers("reg-a"))
    assert gone.status_code == 204, gone.text
    listed = client.get("/threads", headers=make_auth_headers("reg-a")).json()
    assert mine not in {t["thread_id"] for t in listed}
