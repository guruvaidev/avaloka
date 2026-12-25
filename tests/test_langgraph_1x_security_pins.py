"""The LangChain/LangGraph stack is on the 1.x lines, and cryptography is past 44.

Why this is a security test and not a version preference: every advisory against
the 0.x pins is fixed only in a 1.x release -- langchain 1.3.9 and
langchain-anthropic 1.4.6 (GHSA-gr75-jv2w-4656), langchain-core 1.2.22
(GHSA-qh6h-p6c9-ff54, GHSA-2g6r-c272-w58r), langgraph 1.0.10
(GHSA-g48c-2wqr-h844), langgraph-checkpoint 4.1.1 (GHSA-mhr3-j7m5-c7c9,
GHSA-fjqc-hq36-qh5p), langgraph-sdk 0.4.4 (GHSA-w39p-vh2g-g8g5,
GHSA-fvww-7h3r-vfhp), langgraph-api 0.15.0 (GHSA-2c9q-c2q9-qgqv,
GHSA-jfj5-wrj9-63x4, GHSA-4hm6-w6qq-w73v), langchain-openai 1.1.14
(GHSA-r7w7-9xr2-qq2r) -- and the 0.x langgraph line is what held cryptography at
44.0.3 with five open advisories (langgraph 0.6 caps langgraph-sdk <0.3, which
admits only langgraph-api 0.5.x, which caps cryptography <45). cryptography
50.0.0 is the first release past all five.

Two things are held, because they fail differently:

1. the requirement files floor each package at or above its fixed release --
   the API's requirements.txt, and requirements-langgraph-server.txt for the
   server-only langgraph-cli and langgraph-api -- so a resolver cannot be
   handed a vulnerable version;
2. the environment the tests run in has those releases installed, so the gate
   is exercising the stack that ships, not an older one that happened to be
   there.

On the tree before this change every test here fails on an assertion: the
floors read `langgraph>=0.6.7,<0.7` and `cryptography>=42.0.0`, and the
installed set resolves to langgraph 0.6.11 / cryptography 44.0.3.
"""
from __future__ import annotations

import importlib.metadata
import pathlib
import re

import pytest
from packaging.requirements import Requirement
from packaging.version import Version

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: The API's file; the server's file (requirements-langgraph-server.txt) includes it
#: and adds the CLI and langgraph-api, which tests/contract/test_c1_langgraph_server_split.py
#: keeps out of the API's. The inference-service image installs no LangChain at all
#: (tests/test_inference_service_image_deps.py).
REQUIREMENT_FILES = ("requirements.txt",)
SERVER_FILE = "requirements-langgraph-server.txt"

#: package -> the first release past its last advisory (OSV, queried 2026-11-29).
FIXED = {
    "langchain": "1.3.9",
    "langchain-core": "1.2.22",
    "langchain-anthropic": "1.4.6",
    "langgraph": "1.0.10",
    "langgraph-checkpoint": "4.1.1",
    "langgraph-sdk": "0.4.4",
    "cryptography": "50.0.0",
    "langchain-openai": "1.1.14",
    "langchain-text-splitters": "1.1.2",
}
#: Server-only: pinned in requirements-langgraph-server.txt, installed only in the
#: LangGraph server's image, so the API's environment is not required to have it.
FIXED_SERVER_ONLY = {"langgraph-api": "0.15.0"}


def _normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirements(path: str) -> dict[str, list[Requirement]]:
    """name -> every requirement line for it (a package may carry one per marker)."""
    out: dict[str, list[Requirement]] = {}
    for raw in (ROOT / path).read_text().splitlines():
        line = raw.split("#", 1)[0].strip()
        if not line or line.startswith("-"):
            continue
        req = Requirement(line)
        out.setdefault(_normalize(req.name), []).append(req)
    return out


def _floor(req: Requirement) -> Version | None:
    floors = [Version(s.version) for s in req.specifier if s.operator in (">=", "==", "~=")]
    return max(floors) if floors else None


@pytest.mark.parametrize("path", REQUIREMENT_FILES)
@pytest.mark.parametrize("name,fixed", sorted(FIXED.items()))
def test_requirement_files_floor_each_package_at_its_fixed_release(path, name, fixed):
    reqs = _requirements(path).get(name)
    assert reqs, f"{path} does not pin {name}; the resolver may hand it a vulnerable release"
    for req in reqs:
        floor = _floor(req)
        assert floor is not None, f"{path}: `{req}` has no lower bound"
        assert floor >= Version(fixed), (
            f"{path}: `{req}` admits releases before {fixed}, where the advisory is fixed"
        )


@pytest.mark.parametrize("name,fixed", sorted(FIXED_SERVER_ONLY.items()))
def test_server_requirements_floor_langgraph_api_at_its_fixed_release(name, fixed):
    reqs = _requirements(SERVER_FILE).get(name)
    assert reqs, f"{SERVER_FILE} does not pin {name}; the CLI's extra alone admits the 0.5 server"
    for req in reqs:
        floor = _floor(req)
        assert floor is not None and floor >= Version(fixed), (
            f"{SERVER_FILE}: `{req}` admits releases before {fixed}"
        )


def test_langgraph_cli_stays_on_the_line_that_admits_the_fixed_server():
    """langgraph-cli has no 0.5 line; 0.4.44 is the first whose [inmem] extra admits
    every langgraph-api <1.0 (earlier 0.4.x capped it at the 0.5 server), so the
    sdk/api floors above can only be met from there."""
    reqs = _requirements(SERVER_FILE).get("langgraph-cli")
    assert reqs, f"{SERVER_FILE} does not pin langgraph-cli"
    for req in reqs:
        floor = _floor(req)
        assert floor is not None and floor >= Version("0.4.44"), f"`{req}` admits a langgraph-cli older than 0.4.44"


@pytest.mark.parametrize("name,fixed", sorted({**FIXED, **FIXED_SERVER_ONLY}.items()))
def test_installed_release_is_at_or_past_the_fix(name, fixed):
    try:
        installed = importlib.metadata.version(name)
    except importlib.metadata.PackageNotFoundError:
        if name in FIXED_SERVER_ONLY:
            pytest.skip(f"{name} is installed only in the LangGraph server's image")
        pytest.fail(f"{name} is not installed; the gate is not exercising the stack that ships")
    assert Version(installed) >= Version(fixed), (
        f"{name} {installed} is installed; the advisory is fixed in {fixed}"
    )


def test_the_installed_stack_is_the_1x_major():
    """A 0.x langgraph is what capped cryptography; the installed one must be 1.x so the
    code paths the suite exercises are the ones the pins describe."""
    for name in ("langgraph", "langchain", "langchain-core"):
        major = Version(importlib.metadata.version(name)).major
        assert major >= 1, f"{name} is still on a 0.x release"
