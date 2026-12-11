"""The swarm mission API: start a fleet, watch each clone live, read the RL view.

Driven over HTTP through the real server harness. The mission is the real
coordinator on the bundled churn sample with two clones, run on its daemon
thread while the test polls ``/records?after=`` the way the UI does.
"""

from __future__ import annotations

import json
import time

import pytest

from app.api import server
from app.services import session_service
from avaloka.missions import analyze_fireflies
from app.trace import swarm_store
from telemetry_service import schema as ingest

try:  # tests/ as a package, or tests/ on sys.path
    from tests.server_harness import SESSIONS, _do_upload, client, make_auth_headers  # noqa: F401
except ImportError:  # pragma: no cover
    from server_harness import SESSIONS, _do_upload, client, make_auth_headers  # noqa: F401

OWNER = make_auth_headers("swarm-owner")
OTHER = make_auth_headers("someone-else")


@pytest.fixture(autouse=True)
def _fresh_registry(tmp_path, monkeypatch):
    monkeypatch.setenv("AVALOKA_SWARM_OUTPUT_DIR", str(tmp_path / "swarm-out"))
    monkeypatch.delenv("AVALOKA_SWARM_ALLOW_PATHS", raising=False)
    swarm_store.registry.clear()
    yield
    swarm_store.registry.clear()


def _poll_to_completion(client, mission_id, headers, timeout_s=180.0):
    """Poll the live endpoint until done, the way the UI does, every tick."""
    after, records, deadline = 0, [], time.monotonic() + timeout_s
    while time.monotonic() < deadline:
        page = client.get(f"/api/swarm/missions/{mission_id}/records?after={after}&limit=5",
                          headers=headers).json()
        assert page["mission_id"] == mission_id
        assert all(r["seq"] > after for r in page["records"])
        records.extend(page["records"])
        assert page["cursor"] == (records[-1]["seq"] if records else after)
        after = page["cursor"]
        if page["done"]:
            assert page["status"] in ("done", "failed")
            return page["status"], records
        time.sleep(0.05)
    pytest.fail("mission did not finish in time")


def _start(client, headers=OWNER, **body):
    payload = {"source": {"sample": "churn"}, "goal": "what drives churn", "kind": "analyze",
               "workers": 2, **body}
    return client.post("/api/swarm/missions", json=payload, headers=headers)


# ------------------------------------------------------------------- auth
def test_every_route_needs_a_user(client):
    assert client.post("/api/swarm/missions", json={"source": {"sample": "churn"}, "goal": "g"}).status_code == 401
    assert client.get("/api/swarm/missions").status_code == 401
    for suffix in ("", "/records", "/clones/ava-00", "/episodes", "/telemetry", "/understanding",
                   "/understanding/telemetry"):
        assert client.get(f"/api/swarm/missions/nope{suffix}").status_code == 401
    assert client.delete("/api/swarm/missions/nope").status_code == 401


def test_an_unknown_or_foreign_mission_is_404(client):
    for suffix in ("", "/records", "/clones/ava-00", "/episodes", "/telemetry", "/understanding",
                   "/understanding/telemetry"):
        assert client.get(f"/api/swarm/missions/nope{suffix}", headers=OWNER).status_code == 404
    assert client.delete("/api/swarm/missions/nope", headers=OWNER).status_code == 404
    started = _start(client).json()
    mid = started["mission_id"]
    for suffix in ("", "/records", "/clones/ava-00", "/episodes", "/telemetry", "/understanding",
                   "/understanding/telemetry"):
        assert client.get(f"/api/swarm/missions/{mid}{suffix}", headers=OTHER).status_code == 404
    assert client.delete(f"/api/swarm/missions/{mid}", headers=OTHER).status_code == 404
    assert client.get("/api/swarm/missions", headers=OTHER).json() == {"missions": []}
    _poll_to_completion(client, mid, OWNER)


# -------------------------------------------------------------- the demo
def test_a_two_clone_mission_is_served_live_then_whole(client):
    resp = _start(client)
    assert resp.status_code == 200, resp.text
    started = resp.json()
    mid = started["mission_id"]
    assert started["status"] == "running"
    assert started["grant"]["clones"] == 2 and started["grant"]["parallel"] == 2
    assert started["limits"]["max_clones_per_mission"] == started["grant"]["limits"]["max_clones_per_mission"]
    assert started["source"] == {"kind": "sample", "sample": "churn"}
    assert started["persistence"] == "redis"  # the harness has a (fake) cache

    listed = client.get("/api/swarm/missions", headers=OWNER).json()["missions"]
    assert [m["mission_id"] for m in listed] == [mid] and listed[0]["status"] in ("running", "done")

    status, records = _poll_to_completion(client, mid, OWNER)
    assert status == "done"
    assert [r["seq"] for r in records] == list(range(1, len(records) + 1))
    types = [r["type"] for r in records]
    assert types[:2] == ["swarm.requested", "swarm.sharded"] and types[-2:] == ["swarm.merged", "swarm.finished"]
    assert types.count("clone.dispatched") == types.count("clone.returned") == 2
    steps_per_clone = len(analyze_fireflies())
    assert types.count("clone.step.started") == types.count("clone.step.completed") == 2 * steps_per_clone
    # Polling past the end stays done and empty.
    tail = client.get(f"/api/swarm/missions/{mid}/records?after={records[-1]['seq']}", headers=OWNER).json()
    assert tail == {"mission_id": mid, "status": "done", "records": [], "cursor": records[-1]["seq"], "done": True}

    doc = client.get(f"/api/swarm/missions/{mid}", headers=OWNER).json()
    assert doc["status"] == "done" and doc["kind"] == "analyze" and doc["goal"] == "what drives churn"
    assert "records" not in doc
    assert [c["clone_id"] for c in doc["clones"]] == ["ava-00", "ava-01"]
    assert all(len(c["steps"]) == steps_per_clone and c["status"] == "done" for c in doc["clones"])
    assert doc["merge"]["n_rows"] == 1200 and doc["merge"]["verdict"] in {"pass", "warn", "fail"}
    assert doc["grant"]["granted_clones"] == 2 and doc["persistence"] == "redis"
    with_records = client.get(f"/api/swarm/missions/{mid}?records=1", headers=OWNER).json()
    assert [r["seq"] for r in with_records["records"]] == [r["seq"] for r in records]

    clone = client.get(f"/api/swarm/missions/{mid}/clones/ava-01", headers=OWNER).json()
    assert clone["clone_id"] == "ava-01" and clone["mission_id"] == mid
    assert [s["firefly"] for s in clone["steps"]][0] == "data_scout"
    assert clone["records"] and all(r["clone_id"] == "ava-01" for r in clone["records"])
    assert client.get(f"/api/swarm/missions/{mid}/clones/ava-09", headers=OWNER).status_code == 404

    eps = client.get(f"/api/swarm/missions/{mid}/episodes", headers=OWNER).json()
    assert eps["mission_id"] == mid and [e["episode_id"] for e in eps["episodes"]] == ["ava-00", "ava-01"]
    assert all(e["reward"] is None and len(e["steps"]) == steps_per_clone for e in eps["episodes"])
    assert eps["episodes"][0]["context"]["rows"] == 600

    tele = client.get(f"/api/swarm/missions/{mid}/telemetry", headers=OWNER).json()
    events = tele["events"]
    ingest.validate_batch(events)
    assert events[-1]["event_type"] == "swarm.completed" and events[-1]["clones_granted"] == 2
    assert sum(e["event_type"] == "agent.completed" for e in events) == 2 * steps_per_clone
    wire = json.dumps(events)
    for secret in (mid, "churn", "what drives churn", "Ava-00", "ava-00", "tenure"):
        assert secret not in wire, secret

    listed = client.get("/api/swarm/missions", headers=OWNER).json()["missions"]
    assert listed == [{"mission_id": mid, "status": "done", "kind": "analyze", "goal": "what drives churn",
                       "started_at": doc["started_at"], "ended_at": doc["ended_at"], "clones": 2,
                       "verdict": doc["merge"]["verdict"]}]

    # Finished: persisted to the cache under its key, indexed for its user ...
    assert session_service.cache._data.get(f"swarm:{mid}")
    assert mid in session_service.cache._sets.get("user:swarm-owner:swarms", set())
    # ... and served from there once this process has forgotten it.
    swarm_store.registry.clear()
    again = client.get(f"/api/swarm/missions/{mid}", headers=OWNER).json()
    assert again["status"] == "done" and again["persistence"] == "redis" and "records" not in again
    page = client.get(f"/api/swarm/missions/{mid}/records?after=0&limit=3", headers=OWNER).json()
    assert [r["seq"] for r in page["records"]] == [1, 2, 3] and page["done"] is False
    assert client.get("/api/swarm/missions", headers=OWNER).json()["missions"][0]["mission_id"] == mid

    assert client.delete(f"/api/swarm/missions/{mid}", headers=OWNER).json() == {"mission_id": mid, "deleted": True}
    assert client.get(f"/api/swarm/missions/{mid}", headers=OWNER).status_code == 404
    assert client.get("/api/swarm/missions", headers=OWNER).json() == {"missions": []}


def test_it_works_with_no_redis_at_all(client, monkeypatch):
    monkeypatch.setattr(session_service, "cache", None)
    started = _start(client).json()
    assert started["persistence"] == "memory"
    mid = started["mission_id"]
    status, records = _poll_to_completion(client, mid, OWNER)
    assert status == "done" and records[-1]["type"] == "swarm.finished"
    doc = client.get(f"/api/swarm/missions/{mid}", headers=OWNER).json()
    assert doc["persistence"] == "memory" and "lost when the server restarts" in doc["persistence_note"]
    assert len(doc["clones"]) == 2
    ingest.validate_batch(client.get(f"/api/swarm/missions/{mid}/telemetry", headers=OWNER).json()["events"])
    assert client.delete(f"/api/swarm/missions/{mid}", headers=OWNER).status_code == 200
    assert client.get(f"/api/swarm/missions/{mid}", headers=OWNER).status_code == 404


# ------------------------------------------------------------ the request
def test_a_bad_request_is_400_and_starts_nothing(client):
    assert _start(client, source={"sample": "nope"}).status_code == 400
    assert _start(client, source={"sample": "churn", "path": "/x"}).status_code == 400
    assert _start(client, source={"bucket": "x"}).status_code == 400
    assert _start(client, kind="deploy").status_code == 400
    assert _start(client, kind="train").status_code == 400  # no target
    assert _start(client, goal="  ").status_code == 400
    assert _start(client, workers=0).status_code == 400
    assert _start(client, max_parallel=0).status_code == 400
    assert client.post("/api/swarm/missions", json={"goal": "g"}, headers=OWNER).status_code == 422
    assert client.get("/api/swarm/missions", headers=OWNER).json() == {"missions": []}
    assert swarm_store.registry.for_user("swarm-owner") == []


def test_a_server_path_is_refused_unless_explicitly_allowed(client, monkeypatch, tmp_path):
    resp = _start(client, source={"path": "/etc/passwd"})
    assert resp.status_code == 400 and "AVALOKA_SWARM_ALLOW_PATHS" in resp.json()["detail"]
    monkeypatch.setenv("AVALOKA_SWARM_ALLOW_PATHS", "1")
    resp = _start(client, source={"path": str(tmp_path / "missing.csv")})
    assert resp.status_code == 400 and "not a readable file" in resp.json()["detail"]
    assert swarm_store.registry.for_user("swarm-owner") == []


def test_a_thread_resolves_to_its_dataset_for_its_owner_only(client):
    upload = _do_upload(client, user_id="swarm-owner")
    thread_id = upload["thread_id"]
    sess = next(s for s in SESSIONS.values() if s.get("user_id") == "swarm-owner")
    assert sess.get("work_local_input")

    assert _start(client, OTHER, source={"thread_id": thread_id}).status_code == 400
    resp = _start(client, source={"thread_id": thread_id}, workers=1)
    assert resp.status_code == 200, resp.text
    started = resp.json()
    assert started["source"] == {"kind": "thread", "thread_id": thread_id}
    status, records = _poll_to_completion(client, started["mission_id"], OWNER)
    sharded = next(r for r in records if r["type"] == "swarm.sharded")
    # The upload in the harness is the two-row a,b file: that is what was sharded.
    assert sharded["total_rows"] == 2 and sharded["columns"] == ["a", "b"]


def test_the_edition_cap_is_announced_not_silently_applied(client, monkeypatch):
    """The swarm still runs on oss/free, two clones wide, and says so.

    The HTTP route is the console, open on oss since 2026-11-28
    (tests/test_swarm_console_gate.py proves the grant over it); this proof
    drives the service the chat path uses, with the edition the route passes.
    """
    import asyncio

    from app.trace import swarm_service
    from avaloka.swarm_limits import limits_for

    monkeypatch.setenv("AVALOKA_EDITION", "oss")
    over = _start(client, workers=7)
    assert over.status_code == 200 and over.json()["grant"]["clones"] == 2, over.text
    swarm_store.registry.get(over.json()["mission_id"]).thread.join(timeout=180)

    cap = limits_for("oss").max_clones_per_mission
    assert cap == 2

    async def _no_thread(_tid):
        return None

    started = asyncio.run(swarm_service.start_mission(
        "swarm-owner", source={"sample": "churn"}, goal="what drives churn", kind="analyze",
        workers=cap + 5, edition="oss", thread_resolver=_no_thread))
    assert started["grant"]["limited"] is True and started["grant"]["clones"] == cap
    assert started["grant"]["requested_clones"] == cap + 5 and "limited to" in started["grant"]["message"]
    entry = swarm_store.registry.get(started["mission_id"])
    entry.thread.join(timeout=180)
    assert entry.finished and entry.status == "done"
    records = entry.recorder.records
    assert records[0]["granted_clones"] == cap and records[0]["limited"] is True
    assert [r["type"] for r in records].count("clone.dispatched") == cap


def test_a_mission_without_workers_is_sized_from_the_data(client):
    """No ``workers``: the fleet is derived from the source (2.0) and the
    response says how; the harness has no commercial build, so the edition
    runs its preview of two whatever the data says."""
    resp = client.post("/api/swarm/missions", headers=OWNER,
                       json={"source": {"sample": "churn"}, "goal": "what drives churn"})
    assert resp.status_code == 200, resp.text
    started = resp.json()
    grant = started["grant"]
    assert grant["clones"] == 2 and grant["requested_clones"] >= 2
    assert "rows" in grant["derived_from"] and "ceil(rows/25,000)" in grant["derived_from"]
    assert "churn" not in grant["derived_from"]
    status, records = _poll_to_completion(client, started["mission_id"], OWNER)
    assert status == "done"
    assert records[0]["type"] == "swarm.requested" and records[0]["derived_from"] == grant["derived_from"]
    doc = client.get(f"/api/swarm/missions/{started['mission_id']}", headers=OWNER).json()
    assert doc["grant"]["derived_from"] == grant["derived_from"]
    assert "derived_from" not in json.dumps(
        client.get(f"/api/swarm/missions/{started['mission_id']}/telemetry", headers=OWNER).json())


# ---------------------------------------------------------- understanding
def test_understanding_is_served_live_and_its_projection_is_metadata_only(client):
    """The two-layer routes: ``/understanding`` pages the full-fidelity
    records like ``/records`` does; ``/understanding/telemetry`` is the
    projection the ingest accepts, with nothing of the caller's data in it."""
    from avaloka.understanding_trace import AGENT_RECORD, SWARM_RECORD

    mid = _start(client).json()["mission_id"]
    after, pages, deadline = 0, [], time.monotonic() + 180.0
    while time.monotonic() < deadline:
        page = client.get(f"/api/swarm/missions/{mid}/understanding?after={after}&limit=4", headers=OWNER).json()
        assert page["mission_id"] == mid
        assert all(r["type"] in (AGENT_RECORD, SWARM_RECORD) and r["seq"] > after for r in page["records"])
        pages.extend(page["records"])
        assert page["cursor"] == (pages[-1]["seq"] if pages else after)
        after = page["cursor"]
        if page["done"]:
            break
        time.sleep(0.05)
    else:
        pytest.fail("mission did not finish in time")
    assert page["status"] == "done"
    from avaloka.missions import analyze_fireflies

    fireflies = [cls.name for cls in analyze_fireflies()]
    assert [r["type"] for r in pages] == [AGENT_RECORD] * (2 * len(fireflies)) + [SWARM_RECORD]
    # Clones run in parallel, so their steps interleave; each clone's own order is the firefly order.
    for cid in ("ava-00", "ava-01"):
        assert [r["agent"] for r in pages if r.get("clone_id") == cid] == fireflies
    scout = next(r for r in pages if r.get("clone_id") == "ava-00")
    assert scout["data"]["rows"] == 600 and "tenure_months" in scout["data"]["column_names"]  # the caller's own layer
    assert scout["concluded"].startswith("Profiled")
    fleet = pages[-1]
    assert fleet["clones"] == 2 and fleet["steps_total"] == 2 * len(fireflies) and fleet["data"]["rows"] == 1200
    # The same records are in the plain records stream, with the same seqs.
    _, records = _poll_to_completion(client, mid, OWNER)
    assert [r["seq"] for r in pages] == [r["seq"] for r in records if r["type"] in (AGENT_RECORD, SWARM_RECORD)]
    # Polling past the end stays done and empty.
    tail = client.get(f"/api/swarm/missions/{mid}/understanding?after={pages[-1]['seq']}", headers=OWNER).json()
    assert tail == {"mission_id": mid, "status": "done", "records": [], "cursor": pages[-1]["seq"], "done": True}
    # The mission document carries the fleet's record.
    doc = client.get(f"/api/swarm/missions/{mid}", headers=OWNER).json()
    assert doc["understanding"]["steps_total"] == 2 * len(fireflies)
    assert doc["understanding"]["merge"]["verdict"] == doc["merge"]["verdict"]

    tele = client.get(f"/api/swarm/missions/{mid}/understanding/telemetry", headers=OWNER).json()
    events = tele["events"]
    ingest.validate_batch(events)
    assert [e["event_type"] for e in events] == [AGENT_RECORD] * (2 * len(fireflies)) + [SWARM_RECORD]
    assert events[0]["row_count_bucket"] == "0-1e3" and events[-1]["row_count_bucket"] == "1e3-1e4"
    assert events[-1]["clones"] == 2 and events[-1]["steps_per_clone_min"] == len(fireflies)
    wire = json.dumps(events)
    for secret in (mid, "churn", "what drives churn", "Ava-00", "ava-00", "tenure", "Profiled"):
        assert secret not in wire, secret

    # Served from the store once this process has forgotten it, same contract.
    swarm_store.registry.clear()
    page = client.get(f"/api/swarm/missions/{mid}/understanding?after=0&limit=5", headers=OWNER).json()
    assert [r["seq"] for r in page["records"]] == [r["seq"] for r in pages[:5]] and page["done"] is False
    assert len(client.get(f"/api/swarm/missions/{mid}/understanding/telemetry", headers=OWNER).json()["events"]) \
        == 2 * len(fireflies) + 1
    assert client.get(f"/api/swarm/missions/{mid}/understanding", headers=OTHER).status_code == 404
    assert client.get(f"/api/swarm/missions/{mid}/understanding/telemetry", headers=OTHER).status_code == 404


def test_understanding_routes_are_open_on_oss_behind_the_401(client, monkeypatch):
    """The swarm console is in every edition (owner ruling 2026-11-28; it was
    professional/enterprise and answered 403 here before): in the oss edition
    the routes answer 200 for the owner, still 401 with no user, and the
    mission's local understanding.jsonl is written as before."""
    mid = _start(client).json()["mission_id"]
    _poll_to_completion(client, mid, OWNER)
    monkeypatch.setenv("AVALOKA_EDITION", "oss")
    for suffix in ("/understanding", "/understanding/telemetry"):
        resp = client.get(f"/api/swarm/missions/{mid}{suffix}", headers=OWNER)
        assert resp.status_code == 200, resp.text
        assert client.get(f"/api/swarm/missions/{mid}{suffix}").status_code == 401  # no user: still 401
    monkeypatch.delenv("AVALOKA_EDITION")
    assert client.get(f"/api/swarm/missions/{mid}/understanding", headers=OWNER).status_code == 200


def test_an_uploaded_dataset_is_the_mission_source_for_its_owner_only(client):
    upload = _do_upload(client, user_id="swarm-owner")
    dsid = upload["dataset_id"]
    # The harness's save_session keeps no per-user index; index it as the real one does.
    for sid, sess in SESSIONS.items():
        session_service.cache._data[server._k_session(sid)] = json.dumps(sess, default=str)
        session_service.cache._sets.setdefault(server._k_user_sessions(sess["user_id"]), set()).add(sid)
    # What the /swarm page lists is this user's uploads and nobody else's.
    mine = client.get("/datasets", headers=OWNER).json()
    row = next(d for d in mine if d["dataset_id"] == dsid)
    assert row["session_id"] and row["source_kind"] == "uploaded"
    assert dsid not in {d["dataset_id"] for d in client.get("/datasets", headers=OTHER).json()}

    refused = _start(client, OTHER, source={"dataset_id": dsid})
    assert refused.status_code == 400 and "no uploaded dataset" in refused.json()["detail"]
    assert swarm_store.registry.for_user("someone-else") == []

    resp = _start(client, source={"dataset_id": dsid}, workers=1)
    assert resp.status_code == 200, resp.text
    assert resp.json()["source"] == {"kind": "dataset", "dataset_id": dsid}
    status, records = _poll_to_completion(client, resp.json()["mission_id"], OWNER)
    sharded = next(r for r in records if r["type"] == "swarm.sharded")
    assert sharded["total_rows"] == 2 and sharded["columns"] == ["a", "b"]


def test_a_cloud_registration_is_not_offered_as_an_upload(client):
    """A registration may hold only a sample locally; a mission must not pass it off as the data."""
    dsid = _do_upload(client, user_id="swarm-owner")["dataset_id"]
    for sess in SESSIONS.values():
        if sess.get("dataset_id") == dsid:
            sess["source_kind"] = "registered"
    assert _start(client, source={"dataset_id": dsid}).status_code == 400


def test_a_lost_working_copy_is_fetched_back_from_storage(client):
    """After a restart the local file is gone; the mission still reads the upload, and only its owner can."""
    import asyncio
    from pathlib import Path

    dsid = _do_upload(client, user_id="swarm-owner")["dataset_id"]
    sess = next(s for s in SESSIONS.values() if s.get("dataset_id") == dsid)
    before = dict(sess)
    Path(sess["work_local_input"]).unlink()
    Path(sess["sample_local_input"]).unlink()

    assert asyncio.run(server._uploaded_dataset_path(dsid, "someone-else")) is None
    path = asyncio.run(server._uploaded_dataset_path(dsid, "swarm-owner"))
    assert path and Path(path).read_bytes() == b"a,b\n1,2\n3,4\n"
    assert sess == before, "resolving a source must not rewrite the session"
