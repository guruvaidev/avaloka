"""The swarm console is in every edition; the swarm's clone limit still applies.

The console is the live /swarm page and the swarm/trace routes behind it. It
was Professional and Enterprise until the owner's ruling of 2026-11-28 ("swarm
console in all licenses, but swarm limits apply"). These tests enumerate the
console routes from the app itself — anything whose template matches
``app.api.swarm_gate.CONSOLE_PATH_RE`` — and drive each as an open-source,
Free, Professional and Enterprise caller, so the old 403 cannot grow back on
one route unnoticed, and the 401 cannot fall off one. The clone limits (2 on
oss and Free, 16 on Professional, none on Enterprise) are proved over the same
HTTP route that is now open. Driven through the real server harness.
"""

from __future__ import annotations

import pytest

from app.api import swarm_gate
from app.core.editions import EDITIONS, GateReason, swarm_console_gate

try:  # tests/ as a package, or tests/ on sys.path
    from tests.server_harness import client, make_auth_headers  # noqa: F401
except ImportError:  # pragma: no cover
    from server_harness import client, make_auth_headers  # noqa: F401

FREE = make_auth_headers("free-user")
PRO = make_auth_headers("pro-user")
ENT = make_auth_headers("ent-user")
USERS = ("free-user", "pro-user", "ent-user")


@pytest.fixture(autouse=True)
def _no_mission_outlives_its_test(client, tmp_path, monkeypatch):
    """A caller's POST starts a real mission on a daemon thread. Join it and
    let its persist run inside a request before the harness tears down, or
    the thread races the fake cache's dicts in the next test's setup."""
    from app.trace import swarm_store

    monkeypatch.setenv("AVALOKA_SWARM_OUTPUT_DIR", str(tmp_path / "swarm-out"))
    swarm_store.registry.clear()
    yield
    for user in USERS:
        for entry in swarm_store.registry.for_user(user):
            if entry.thread is not None:
                entry.thread.join(timeout=180)
    client.get("/version")
    swarm_store.registry.clear()


#: What the old gate answered a Free caller. No console route may any more.
OLD_GATE = 403


def _as_plan(monkeypatch, plan: str) -> None:
    import app.api.server as server

    monkeypatch.delenv("AVALOKA_EDITION", raising=False)
    monkeypatch.setattr(server, "resolve_plan", lambda uid, _p=plan: _p)


def _as_edition(monkeypatch, edition: str) -> None:
    """oss is the install (AVALOKA_EDITION); the hosted plans are the caller's."""
    if edition == "oss":
        monkeypatch.setenv("AVALOKA_EDITION", "oss")
    else:
        _as_plan(monkeypatch, edition)


def _commercial_build(monkeypatch) -> None:
    """The paid limits exist only in a commercial build; the harness has none,
    so the probe is stood in for the way tests/test_swarm_capability_api.py does."""
    import app.core.editions as editions
    import avaloka.swarm_limits as sl

    monkeypatch.setattr(sl, "commercial_build", lambda: True)
    monkeypatch.setattr(editions, "commercial_build", lambda: True)


def console_routes():
    """(method, concrete path, template) for every route the regex names, from the app."""
    from app.api.server import app

    found = []
    for route in app.routes:
        path = getattr(route, "path", None)
        if not path or not swarm_gate.is_console_path(path):
            continue
        concrete = path.replace("{thread_id}", "t-1").replace("{mission_id}", "m-1").replace("{clone_id}", "ava-00")
        for method in sorted(getattr(route, "methods", None) or ()):
            if method in ("HEAD", "OPTIONS"):
                continue
            found.append((method, concrete, path))
    return found


def _hit(client, method, path, headers):
    body = {"source": {"sample": "churn"}, "goal": "g"} if method == "POST" else None
    return client.request(method, path, json=body, headers=headers)


def _start(client, headers, workers: int):
    return client.post("/api/swarm/missions", headers=headers,
                       json={"source": {"sample": "churn"}, "goal": "what drives churn", "kind": "analyze",
                             "workers": workers})


def _stub_dispatch(monkeypatch):
    """Record the clone count the coordinator grants instead of running a
    fleet: sixteen real sub-Avalokas are not what the limit test is about.

    The service hands ``coordinate`` the *requested* count and the edition's
    limits; ``coordinate`` applies ``grant`` itself, records ``swarm.requested``
    and only then shards and dispatches (``_coordinate``). Stubbing below the
    grant keeps that enforcement real and skips only the fleet."""
    from avaloka.coordinator import MainAvaloka

    granted = []

    def _coordinate(self, source, out, allowed, rec, started, **kwargs):
        granted.append(allowed.clones)

    monkeypatch.setattr(MainAvaloka, "_coordinate", _coordinate)
    return granted


# ------------------------------------------------------------------ the gate
def test_the_route_family_is_the_console_and_nothing_else():
    paths = {p for _, _, p in console_routes()}
    for expected in ("/api/swarm/missions", "/api/swarm/missions/{mission_id}/records",
                     "/api/swarm/missions/{mission_id}/telemetry", "/api/agent-metrics"):
        assert expected in paths, expected
    # The user's own trace and planner graph were never the console.
    for open_path in swarm_gate.OPEN_EVERYWHERE:
        assert open_path not in paths, open_path
        assert not swarm_gate.is_console_path(open_path)


@pytest.mark.parametrize("edition", list(EDITIONS))
def test_every_console_route_is_open_to_every_edition(client, monkeypatch, edition):
    """Failed before 2026-11-28 on oss and free with 403 swarm_console_unavailable."""
    _as_edition(monkeypatch, edition)
    routes = console_routes()
    assert routes
    for method, path, template in routes:
        resp = _hit(client, method, path, FREE)
        # Past the gate the route answers for itself: 200, or 404 for the
        # made-up mission and thread ids. Never the old gate's 403.
        assert resp.status_code in (200, 404), (edition, method, template, resp.status_code, resp.text)
        assert resp.status_code != OLD_GATE


@pytest.mark.parametrize("edition", ["oss", "free"])
def test_anonymous_callers_still_get_401_on_every_console_route(client, monkeypatch, edition):
    """Opening the console to every edition did not open it to nobody."""
    _as_edition(monkeypatch, edition)
    for method, path, template in console_routes():
        assert _hit(client, method, path, None).status_code == 401, (method, template)


def test_the_thread_trace_and_planner_graph_stay_open_on_oss(client, monkeypatch):
    """The owner's first 1.7 ask: a user sees how their prompt was acted upon,
    in every edition -- and now the operator's console beside it."""
    try:
        from tests.test_agent_trace import _chat
    except ImportError:  # pragma: no cover
        from test_agent_trace import _chat

    monkeypatch.setenv("AVALOKA_EDITION", "oss")
    thread_id, body = _chat(client, monkeypatch, user="oss-user")
    headers = make_auth_headers("oss-user")
    trace = client.get(body["trace_url"], headers=headers)
    assert trace.status_code == 200, trace.text
    assert trace.json()["thread_id"] == thread_id
    graph = client.get(f"/threads/{thread_id}/planner-graph?format=json", headers=headers)
    assert graph.status_code == 200, graph.text
    assert client.get("/api/agent-metrics", headers=headers).status_code == 200


def test_the_dependency_is_declared_on_the_route_not_hidden_in_its_body():
    """Structural: each matched route carries require_swarm_console as a
    dependency, so the 401 and the one place the decision lives stay on the
    signature even now that the decision is OPEN."""
    from app.api.server import app, require_swarm_console

    for route in app.routes:
        path = getattr(route, "path", None)
        if not path or not swarm_gate.is_console_path(path):
            continue
        calls = [d.call for d in route.dependant.dependencies]
        assert require_swarm_console in calls, path


# ----------------------------------------------------------- the capability
def test_capabilities_tell_the_ui_the_console_is_open_and_state_the_limit(client, monkeypatch):
    """Failed before 2026-11-28: free and oss read enabled False, reason commercial."""
    _as_plan(monkeypatch, "free")
    free = client.get("/api/capabilities", headers=FREE).json()["features"]
    assert free["swarm_console"] == {
        "enabled": True, "reason": "open", "page": "/swarm",
        "message": swarm_gate.explain_swarm_console("free"),
    }
    assert "every edition" in free["swarm_console"]["message"]
    assert "up to 2 clones" in free["swarm_console"]["message"]
    # The swarm itself is still at the preview limit.
    assert free["swarm"]["limits"]["max_clones_per_mission"] == 2

    _as_plan(monkeypatch, "professional")
    pro = client.get("/api/capabilities", headers=PRO).json()["features"]
    assert pro["swarm_console"]["enabled"] is True and pro["swarm_console"]["reason"] == "open"

    monkeypatch.setenv("AVALOKA_EDITION", "oss")
    oss = client.get("/api/capabilities").json()["features"]
    assert oss["swarm_console"]["enabled"] is True and oss["swarm"]["enabled"] is not None
    assert "up to 2 clones" in oss["swarm_console"]["message"]


# -------------------------------------------------------- the limit, over HTTP
def test_the_third_clone_is_refused_on_oss_and_free_but_the_console_answers(client, monkeypatch):
    """Failed before 2026-11-28 with 403: the route was the console. Now it is
    open and the preview limit applies there: a request for three clones runs
    two, says so, and dispatches exactly two."""
    from app.trace import swarm_store

    for edition, headers, user in (("oss", FREE, "free-user"), ("free", FREE, "free-user")):
        _as_edition(monkeypatch, edition)
        resp = _start(client, headers, workers=3)
        assert resp.status_code == 200, (edition, resp.status_code, resp.text)
        started = resp.json()
        grant = started["grant"]
        assert grant["requested_clones"] == 3 and grant["clones"] == 2 and grant["limited"] is True, grant
        assert "limited to 2 clones" in grant["message"], grant["message"]
        entry = swarm_store.registry.get(started["mission_id"])
        entry.thread.join(timeout=180)
        assert entry.finished and entry.status == "done", (edition, entry.status)
        records = entry.recorder.records
        assert records[0]["granted_clones"] == 2 and records[0]["limited"] is True
        assert [r["type"] for r in records].count("clone.dispatched") == 2, edition
        # The console the same caller now reads shows that mission, two clones wide.
        doc = client.get(f"/api/swarm/missions/{started['mission_id']}", headers=headers).json()
        assert doc["grant"]["granted_clones"] == 2 and len(doc["clones"]) == 2
        swarm_store.registry.clear()


def test_the_seventeenth_clone_is_refused_on_professional_and_granted_on_enterprise(client, monkeypatch):
    """The paid limits over the same route: 17 asked for is 16 on Professional
    and 17 on Enterprise. The fleet is not run; what the coordinator granted is."""
    _commercial_build(monkeypatch)
    granted = _stub_dispatch(monkeypatch)
    from app.trace import swarm_store

    _as_plan(monkeypatch, "professional")
    pro = _start(client, PRO, workers=17)
    assert pro.status_code == 200, pro.text
    grant = pro.json()["grant"]
    assert grant["requested_clones"] == 17 and grant["clones"] == 16 and grant["limited"] is True, grant
    assert "limited to 16 clones" in grant["message"]
    swarm_store.registry.get(pro.json()["mission_id"]).thread.join(timeout=30)

    _as_plan(monkeypatch, "enterprise")
    ent = _start(client, ENT, workers=17)
    assert ent.status_code == 200, ent.text
    grant = ent.json()["grant"]
    assert grant["requested_clones"] == 17 and grant["clones"] == 17 and grant["limited"] is False, grant
    swarm_store.registry.get(ent.json()["mission_id"]).thread.join(timeout=30)

    assert granted == [16, 17]
    # The mission's own record agrees with the response.
    for resp, clones in ((pro, 16), (ent, 17)):
        first = swarm_store.registry.get(resp.json()["mission_id"]).recorder.records[0]
        assert first["type"] == "swarm.requested" and first["granted_clones"] == clones


def test_a_paid_edition_without_the_commercial_build_gets_the_preview(client, monkeypatch):
    """The limit follows installed code, as the capability matrix does: a
    professional plan on the open-source build runs the preview of two."""
    granted = _stub_dispatch(monkeypatch)
    from app.trace import swarm_store

    _as_plan(monkeypatch, "professional")
    resp = _start(client, PRO, workers=5)
    assert resp.status_code == 200, resp.text
    assert resp.json()["grant"]["clones"] == 2
    swarm_store.registry.get(resp.json()["mission_id"]).thread.join(timeout=30)
    assert granted == [2]


# ------------------------------------------------------------- the decision
def test_the_gate_is_open_in_every_edition():
    """Failed before 2026-11-28: oss and free were COMMERCIAL."""
    for edition in EDITIONS:
        assert swarm_console_gate(edition) is GateReason.OPEN, edition
    # Unknown and missing editions resolve to oss, which is open too.
    assert swarm_console_gate(None) is GateReason.OPEN
    assert swarm_console_gate("platinum") is GateReason.OPEN


def test_the_explanation_states_the_edition_s_limit_and_names_no_upsell():
    for edition in EDITIONS:
        line = swarm_gate.explain_swarm_console(edition)
        assert "every edition" in line and "Professional and Enterprise" not in line, (edition, line)
    assert "up to 2 clones" in swarm_gate.explain_swarm_console("oss")
    assert "up to 2 clones" in swarm_gate.explain_swarm_console("free")
    assert swarm_gate.console_capability("free")["enabled"] is True


def test_the_swarm_is_not_gated_by_the_console():
    """The owner's line: the swarm runs everywhere, capped where clones are dispatched."""
    from app.core.editions import GATE_REASON, resolve_capabilities

    assert GATE_REASON["swarm_intelligence"] is GateReason.OPEN
    for edition in EDITIONS:
        assert resolve_capabilities("avaloka_hosted", edition, has_commercial_build=False).swarm_intelligence
