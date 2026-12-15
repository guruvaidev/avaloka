"""The MTA agent's HEAD on an http(s) dataset URI must not follow a redirect
onto a non-public address (1.0.1 PR #829's gate, applied to the agent's own
copy of get_file_size). The URI is conversation state, so a user can say
"train on https://files.example.com/x.csv" and have that host answer with a
302 to the metadata server; the API pod must not make that second request.

The image's ``source_guard`` is the reference implementation; the agent uses
a copy under ``app/agents/mta_v2`` because the image directory is a flat
module layout, not a package. The last test keeps the two from drifting.
"""

from __future__ import annotations

import socket
from pathlib import Path
from types import SimpleNamespace

import pytest

from app.agents.mta_v2 import agent as agent_mod

REPO = Path(__file__).resolve().parents[1]
PUBLIC_HOST = "files.example.com"
METADATA = "http://169.254.169.254/computeMetadata/v1/"


def _fake_getaddrinfo(host, port, *args, **kwargs):
    ip = {PUBLIC_HOST: "93.184.216.34", "169.254.169.254": "169.254.169.254"}.get(host)
    if ip is None:
        raise socket.gaierror(f"no such host {host}")
    return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port or 80))]


class _RedirectingServer:
    """What ``requests.head`` would do: with allow_redirects it follows the 302
    itself and the caller never sees the hop; without it, the 302 comes back."""

    def __init__(self):
        self.fetched: list[str] = []

    def head(self, url, allow_redirects=False, timeout=None, **_):
        self.fetched.append(url)
        if url.startswith(f"https://{PUBLIC_HOST}/"):
            if allow_redirects:
                return self.head(METADATA, allow_redirects=True, timeout=timeout)
            return SimpleNamespace(status_code=302, headers={"Location": METADATA})
        if url.startswith(METADATA):
            return SimpleNamespace(status_code=200, headers={"Content-Length": "4096"})
        raise AssertionError(f"unexpected url {url}")


@pytest.fixture
def server(monkeypatch):
    srv = _RedirectingServer()
    monkeypatch.setattr(socket, "getaddrinfo", _fake_getaddrinfo)
    monkeypatch.setattr(agent_mod.requests, "head", srv.head)
    import app.agents.mta_v2.source_guard as sg
    monkeypatch.setattr(sg.requests, "head", srv.head)
    return srv


def _agent():
    return agent_mod.ModelTrainingAgent.__new__(agent_mod.ModelTrainingAgent)


def test_redirect_to_metadata_server_is_not_followed(server):
    size = _agent()._get_file_size(f"https://{PUBLIC_HOST}/sales.csv")
    assert size is None, "the size came from the metadata server's reply"
    assert all(not u.startswith(METADATA) for u in server.fetched), server.fetched
    assert server.fetched == [f"https://{PUBLIC_HOST}/sales.csv"]


def test_public_source_still_measured(server, monkeypatch):
    def head(url, allow_redirects=False, timeout=None, **_):
        server.fetched.append(url)
        return SimpleNamespace(status_code=200, headers={"Content-Length": "2048"})
    monkeypatch.setattr(agent_mod.requests, "head", head)
    import app.agents.mta_v2.source_guard as sg
    monkeypatch.setattr(sg.requests, "head", head)
    assert _agent()._get_file_size(f"https://{PUBLIC_HOST}/sales.csv") == 2048


def test_agent_guard_is_the_image_guard():
    image = REPO / "app/agents/mta_v2/inference_service_image/source_guard.py"
    app_copy = REPO / "app/agents/mta_v2/source_guard.py"
    assert app_copy.read_bytes() == image.read_bytes(), "the two source_guard.py copies have drifted"
