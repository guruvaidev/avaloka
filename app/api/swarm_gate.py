"""The swarm console gate: one dependency for every swarm/trace route.

The swarm runs in every edition (``app.core.editions``: OPEN, capped per
edition by ``swarm_limits``). The *console* — the live /swarm page, the
mission routes that feed it (records, clones, episodes, per-clone telemetry)
and the operator's agent metrics — is open in every edition too, by owner
ruling (2026-11-28: "swarm console in all licenses, but swarm limits apply").
It was Professional and Enterprise before that. The thread trace
(``/threads/{id}/trace``) and the planner graph in every format are NOT
console: they show a user how their own prompt was acted upon. This module
keeps the decision a FastAPI dependency so a route states the gate in its
signature, and so the decision has one place to change::

    @app.get("/api/swarm/missions")
    async def list_swarm_missions(user_id: str = Depends(require_swarm_console)):
        ...

The dependency answers 401 without a user, in every edition, and then applies
:func:`app.core.editions.swarm_console_gate` -- OPEN everywhere today, so an
authenticated caller of any edition passes. ``/api/capabilities`` still
carries the block under ``features.swarm_console`` (``enabled``, ``reason``,
the one line from :func:`app.core.editions.explain_swarm_console`), so a UI
reads the contract rather than the plan name. The clone limit is not a gate:
``POST /api/swarm/missions`` grants at most the edition's clones
(``avaloka.swarm_limits``) and says so in its response.

:data:`CONSOLE_PATH_RE` names the route family. The contract test enumerates
``app.routes`` against it and drives every match as an oss, Free, Professional
and Enterprise caller, so a route that regrows the old 403 -- or drops the
401 -- fails the suite.
"""

from __future__ import annotations

import re
from typing import Any, Awaitable, Callable, Dict, Optional

from fastapi import HTTPException, Request, status

from app.core.editions import GateReason, explain_swarm_console, swarm_console_gate

#: Every path that belongs to the console. Keep it a regex over the *route
#: template* (``{thread_id}``), not over concrete URLs.
CONSOLE_PATH_RE = re.compile(
    r"^(?:/api/swarm(?:/|$)"            # missions, records, clones, episodes, telemetry
    r"|/api/agent-metrics"               # per-agent aggregates across a user's traces
    r"|/api/trace(?:/|$)"                # room for the advanced-telemetry routes
    r"|/api/agent-trace(?:/|$))"
)

#: Open in every edition, by the owner's first 1.7 ask: a user sees how their
#: prompt was acted upon. The contract test holds these at 200 on oss.
OPEN_EVERYWHERE = ("/threads/{thread_id}/trace", "/threads/{thread_id}/planner-graph")

#: The 403 ``code`` a UI switches on. Nothing emits it today (every edition
#: passes the gate); kept so a client written against the 1.7 contract still
#: parses, and so a future gate has its name.
GATE_CODE = "swarm_console_unavailable"
CONSOLE_PAGE = "/swarm"


def is_console_path(path: str) -> bool:
    return bool(CONSOLE_PATH_RE.match(path or ""))


def console_capability(edition: Optional[str]) -> Dict[str, Any]:
    """The ``features.swarm_console`` block of /api/capabilities for ``edition``."""
    reason = swarm_console_gate(edition)
    return {
        "enabled": reason is GateReason.OPEN,
        "reason": reason.value,
        "page": CONSOLE_PAGE,
        "message": explain_swarm_console(edition),
    }


def gate_detail(edition: Optional[str]) -> Dict[str, Any]:
    """The 403 body. ``code`` is what the UI switches on."""
    return {
        "code": GATE_CODE,
        "reason": swarm_console_gate(edition).value,
        "edition": edition,
        "message": explain_swarm_console(edition),
    }


def dependency(
    resolve_user_id: Callable[[Request], Optional[str]],
    caller_edition: Callable[[Request], Awaitable[str]],
) -> Callable[[Request], Awaitable[str]]:
    """Build the dependency from the server's own identity helpers.

    Taking them as arguments keeps this module importable without
    ``app.api.server`` (and so testable without the HTTP stack); the server
    binds it once as ``require_swarm_console``.
    """

    async def require_swarm_console(request: Request) -> str:
        user_id = resolve_user_id(request)
        if not user_id:
            raise HTTPException(status.HTTP_401_UNAUTHORIZED, "Missing or invalid auth token")
        edition = await caller_edition(request)
        if swarm_console_gate(edition) is not GateReason.OPEN:
            raise HTTPException(status.HTTP_403_FORBIDDEN, gate_detail(edition))
        return user_id

    return require_swarm_console
