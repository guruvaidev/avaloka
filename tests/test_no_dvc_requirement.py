"""dvc is not a dependency, and neither is anything that only it brought in.

dvc was listed in requirements.txt and in the inference-service image's
requirements, and nothing in app/ or avaloka/ imports or runs it. It was the
only parent of pygit2 (GPL-2.0 with a linking exception), grandalf (GPL-2.0 or
EPL-1.0), asyncssh and dulwich (via scmrepo), and of diskcache, which carries an
open advisory. These checks keep it from coming back by a stray line.
"""
from __future__ import annotations

import pathlib
import re

ROOT = pathlib.Path(__file__).resolve().parents[1]

#: Distribution names, normalised (lower case, runs of - _ . become -).
DENIED = {"dvc", "dvc-data", "dvc-objects", "dvc-render", "dvc-task", "dvc-http",
          "dvc-studio-client", "scmrepo", "pygit2", "grandalf", "diskcache"}

_NAME = re.compile(r"^\s*([A-Za-z0-9][A-Za-z0-9._-]*)")


def _norm(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _requirement_files() -> list[pathlib.Path]:
    files = [p for p in ROOT.rglob("*requirements*.txt")
             if "node_modules" not in p.parts and ".git" not in p.parts]
    return sorted(files)


def denied_in(text: str) -> list[str]:
    """Denied names that a requirements text actually requires (comments ignored)."""
    found = []
    for line in text.splitlines():
        code = line.split("#", 1)[0]
        m = _NAME.match(code)
        if m and _norm(m.group(1)) in DENIED:
            found.append(_norm(m.group(1)))
    return found


def test_the_denylist_check_can_fail():
    assert denied_in("dvc>=3.0.0\n") == ["dvc"]
    assert denied_in("DVC_Data==1\nPyGit2\n") == ["dvc-data", "pygit2"]
    assert denied_in("# dvc is not a dependency\nkedro>=0.19\n") == []


def test_requirement_files_are_found():
    names = {p.name for p in _requirement_files()}
    assert "requirements.txt" in names and len(_requirement_files()) >= 6


def test_no_requirement_file_names_dvc_or_what_only_it_brought():
    bad = {str(p.relative_to(ROOT)): denied_in(p.read_text(encoding="utf-8"))
           for p in _requirement_files()}
    assert {k: v for k, v in bad.items() if v} == {}


def test_pyproject_does_not_name_them():
    text = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
    quoted = re.findall(r'"([A-Za-z0-9][A-Za-z0-9._-]*)\s*(?:[<>=!~\[;]|")', text)
    assert sorted({_norm(q) for q in quoted} & DENIED) == []


def test_no_python_module_imports_dvc():
    pat = re.compile(r"^\s*(?:import|from)\s+(dvc|pygit2|grandalf|scmrepo|diskcache)\b", re.M)
    hits = []
    for top in ("app", "avaloka", "telemetry_service"):
        for p in (ROOT / top).rglob("*.py"):
            if pat.search(p.read_text(encoding="utf-8", errors="ignore")):
                hits.append(str(p.relative_to(ROOT)))
    assert hits == []
