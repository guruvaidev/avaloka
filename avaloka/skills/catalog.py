"""The breadth catalogue's thin layer over :mod:`avaloka.skills.schema`: the course
topics a skill may cite, the licence-checked public datasets it may name, and the
rendered index (``docs/skills/CATALOG.md``) and backlog (``docs/skills/BACKLOG.md``).

Parsing and validation live in :mod:`avaloka.skills.schema`; nothing here re-reads a
vocabulary. ``python -m avaloka.skills.catalog --write`` renders the two documents,
and ``tests/skills/test_breadth.py`` fails when they are stale.
"""

from __future__ import annotations

import json
import math
import re
from collections import Counter
from pathlib import Path
from typing import Any, Iterator, Mapping

from . import primitives
from .schema import SKILLS_ROOT, Skill, load_all

DOCS = SKILLS_ROOT.parent.parent / "docs" / "skills"
TOPICS_PATH = DOCS / "TOPICS.md"
PUBLIC_PATH = DOCS / "PUBLIC_DATASETS.md"


def _rows(path: Path, width: int) -> Iterator[list[str]]:
    for line in path.read_text(encoding="utf-8").splitlines():
        if not line.startswith("|"):
            continue
        cells = [c.strip() for c in line.strip().strip("|").split("|")]
        if len(cells) != width or set(cells[0]) <= {"-"} or cells[0].lower() in ("topic", "name"):
            continue
        yield cells


def load_topics(path: Path = TOPICS_PATH) -> set[str]:
    """Topic names: the first column of the table in ``docs/skills/TOPICS.md``."""
    return {cells[0] for cells in _rows(path, 2)}


def load_public_datasets(path: Path = PUBLIC_PATH) -> dict[str, dict[str, str]]:
    """name -> {url, spdx, attribution} for the licence-checked public datasets."""
    return {c[0]: {"url": c[1], "spdx": c[2], "attribution": c[3]} for c in _rows(path, 4)}


def jsonable(value: Any) -> Any:
    """A reference() result as JSON the golden can hold: floats rounded, numpy and tuples flattened."""
    if isinstance(value, dict):
        return {str(k): jsonable(v) for k, v in value.items()}
    if isinstance(value, (list, tuple, set)):
        return [jsonable(v) for v in (sorted(value) if isinstance(value, set) else value)]
    if isinstance(value, bool):
        return value
    if hasattr(value, "item") and not isinstance(value, (str, bytes)):     # numpy scalar
        value = value.item()
    if isinstance(value, float):
        if math.isnan(value) or math.isinf(value):
            return str(value)
        return round(value, 6)
    if isinstance(value, (int, str)) or value is None:
        return value
    return str(value)


#: The furthest either bound of a golden range may sit from the recorded value, relative to it.
MAX_RANGE_REACH = 1e-4

#: The loosest relative tolerance a golden may declare. The iterative fits sit at 1e-4 or
#: below; the one field above that is a random forest's cross-validated score, which moves
#: by up to 2e-3 between macOS and Linux (see its golden's ``tolerance_reason``).
MAX_RTOL = 5e-3


class GoldenError(ValueError):
    """A golden whose tolerances or ranges name a field that is not a float, or are too loose."""


def _walk(value: Any, path: str = "") -> Iterator[tuple[str, Any]]:
    if isinstance(value, dict):
        for k, v in value.items():
            yield from _walk(v, f"{path}.{k}" if path else str(k))
    elif isinstance(value, list):
        for v in value:
            yield from _walk(v, path)          # a list's items share their field's name
    else:
        yield path, value


def load_golden(path: Path) -> dict[str, Any]:
    """Read ``expected.json`` and refuse a tolerance or range on anything but a float field.

    ``tolerances`` is an optional ``{field: rtol}`` mapping, the field a dotted path
    into ``reference`` (a list field names all its items). It exists for the few
    fields that an iterative fit produces (Holt-Winters, STL), where the BLAS behind
    numpy moves the optimum in the fourth or fifth significant figure between macOS
    and Linux. Ids, counts, verdicts, labels and chosen methods are never tolerated:
    a tolerance on an int, bool or string field is a :class:`GoldenError`.

    ``ranges`` is an optional ``{field: [lo, hi]}`` mapping for a float field that is
    compared with fixed bounds instead of a relative tolerance. The bounds must hold
    the recorded value, each may be at most ``MAX_RANGE_REACH`` (relative) from it,
    and the field cannot also carry a tolerance.
    """
    golden = json.loads(path.read_text(encoding="utf-8"))
    tol = golden.get("tolerances", {})
    fields = {}
    for name, value in _walk(golden["reference"]):
        fields.setdefault(name, []).append(value)
    for field, rtol in tol.items():
        if field not in fields:
            raise GoldenError(f"{path}: tolerance on unknown field {field!r}")
        if not isinstance(rtol, float) or not 0 < rtol <= MAX_RTOL:
            raise GoldenError(f"{path}: tolerance for {field!r} must be a float in (0, {MAX_RTOL:g}], got {rtol!r}")
        bad = [v for v in fields[field] if isinstance(v, bool) or not isinstance(v, float)]
        if bad:
            raise GoldenError(f"{path}: tolerance on {field!r} but it holds non-float values {bad[:3]}")
    for field, bounds in golden.get("ranges", {}).items():
        if field not in fields:
            raise GoldenError(f"{path}: range on unknown field {field!r}")
        if field in tol:
            raise GoldenError(f"{path}: {field!r} has both a tolerance and a range")
        if not (isinstance(bounds, list) and len(bounds) == 2 and all(isinstance(b, float) for b in bounds)
                and bounds[0] < bounds[1]):
            raise GoldenError(f"{path}: range for {field!r} must be two floats [lo, hi] with lo < hi, got {bounds!r}")
        bad = [v for v in fields[field] if isinstance(v, bool) or not isinstance(v, float)]
        if bad:
            raise GoldenError(f"{path}: range on {field!r} but it holds non-float values {bad[:3]}")
        lo, hi = bounds
        for v in fields[field]:
            if not lo <= v <= hi:
                raise GoldenError(f"{path}: recorded {field!r} {v!r} is outside its range {bounds}")
            if max(v - lo, hi - v) > MAX_RANGE_REACH * abs(v):
                raise GoldenError(f"{path}: range for {field!r} {bounds} reaches more than "
                                  f"{MAX_RANGE_REACH:.2%} from {v!r}")
    return golden


def golden_mismatches(expected: Any, got: Any, tolerances: Mapping[str, float], path: str = "",
                      ranges: Mapping[str, list[float]] | None = None) -> list[str]:
    """Fields where ``got`` is outside its range or differs from ``expected`` beyond its
    tolerance (exact when it has neither)."""
    ranges = ranges or {}
    out: list[str] = []
    if isinstance(expected, dict):
        if not isinstance(got, dict) or set(expected) != set(got):
            return [f"{path or '<root>'}: keys {sorted(expected) if isinstance(expected, dict) else expected} "
                    f"!= {sorted(got) if isinstance(got, dict) else got}"]
        for k in expected:
            out += golden_mismatches(expected[k], got[k], tolerances, f"{path}.{k}" if path else str(k), ranges)
    elif isinstance(expected, list):
        if not isinstance(got, list) or len(got) != len(expected):
            return [f"{path}: {expected!r} != {got!r}"]
        for e, g in zip(expected, got):
            out += golden_mismatches(e, g, tolerances, path, ranges)
    else:
        rtol = tolerances.get(path)
        number = isinstance(expected, float) and isinstance(got, (int, float)) and not isinstance(got, bool)
        if path in ranges and number:
            lo, hi = ranges[path]
            if not lo <= got <= hi:
                out.append(f"{path}: {got!r} outside range [{lo}, {hi}] (recorded {expected!r})")
        elif rtol is not None and number:
            if abs(got - expected) > rtol * max(abs(expected), 1e-12):
                out.append(f"{path}: {got!r} != {expected!r} beyond rtol {rtol}")
        elif expected != got:
            out.append(f"{path}: {got!r} != {expected!r}")
    return out


def planned_primitives(skill: Skill) -> list[str]:
    return [s.target for s in skill.steps
            if s.kind == "primitive" and primitives.PRIMITIVES[s.target].status == "planned"]


_HEAD = """# Avaloka skill catalogue

One row per `avaloka/skills/<domain>/<name>/SKILL.md`, rendered by
`python -m avaloka.skills.catalog --write`; `tests/skills/test_breadth.py` fails when stale.

**Level** is the planner's coarse routing key. **Status** is `ready` when every step
resolves to a primitive that is on disk (`avaloka.skills.primitives`, status
`implemented`) **and** the skill's seeded generator proves its reference method
recovers the planted truth (`tests/skills/test_breadth.py`, with a golden under
`tests/skills/golden/`). `planned` means a named primitive is missing; those are the
developer backlog in `BACKLOG.md`. The schema is `avaloka/skills/schema.py`
(design `docs/design/1.7-ANALYSIS-SKILLS.md`, extended by the v1.1 list in this PR).

**Blogs** are indices into the 100 product-value blogs. **Topics** are course-topic
names from `TOPICS.md` (names only, cited by course). Public datasets a skill names
are the licence-checked rows of `PUBLIC_DATASETS.md`.

"""

_BACKLOG_HEAD = """# Planned primitives (developer backlog)

Rendered from `avaloka.skills.primitives` (status `planned`) by
`python -m avaloka.skills.catalog --write`. A skill whose steps name one of these is
`status: planned`; when the primitive lands, flip its status to `implemented` with its
import path, add the skill's `reference()` / `check()` and golden, and flip the skill.

"""


def summary_counts(skills: list[Skill]) -> str:
    by = {"status": Counter(s.status for s in skills), "level": Counter(s.level for s in skills),
          "domain": Counter(s.domain for s in skills)}
    return (f"**{len(skills)} skills** · " + " · ".join(f"{k} {v}" for k, v in sorted(by['status'].items()))
            + "\n\nLevels: " + ", ".join(f"{k} {v}" for k, v in sorted(by["level"].items()))
            + "\n\nDomains: " + ", ".join(f"{k} {v}" for k, v in sorted(by["domain"].items())) + "\n\n")


def render_catalog(skills: list[Skill]) -> str:
    lines = ["| # | skill | domain | level | blogs | topics | status |", "|---|---|---|---|---|---|---|"]
    for i, s in enumerate(skills, 1):
        planned = planned_primitives(s)
        status = s.status + (f" ({', '.join(planned)})" if planned else "")
        blogs = ",".join(str(b) for b in getattr(s, "blogs", ()) or ())
        lines.append(f"| {i} | {s.name} | {s.domain} | {s.level} | {blogs} | {'; '.join(s.references)} | {status} |")
    return "\n".join(lines) + "\n"


def render_backlog(skills: list[Skill]) -> str:
    waiting: dict[str, list[str]] = {k: [] for k, v in primitives.PRIMITIVES.items() if v.status == "planned"}
    for s in skills:
        for p in planned_primitives(s):
            waiting[p].append(s.id)
    lines = ["| primitive | what it must do | skills waiting |", "|---|---|---|"]
    for pid, names in waiting.items():
        lines.append(f"| `{pid}` | {primitives.PRIMITIVES[pid].title} | {', '.join(names) or '—'} |")
    return "\n".join(lines) + "\n"


def write_docs(docs: Path = DOCS) -> list[Skill]:
    skills = load_all()
    (docs / "CATALOG.md").write_text(_HEAD + summary_counts(skills) + render_catalog(skills), encoding="utf-8")
    (docs / "BACKLOG.md").write_text(_BACKLOG_HEAD + render_backlog(skills), encoding="utf-8")
    return skills


if __name__ == "__main__":  # pragma: no cover
    import sys
    if "--write" in sys.argv:
        print(f"wrote CATALOG.md and BACKLOG.md for {len(write_docs())} skills")
    else:
        for s in load_all():
            print(f"{s.id}\t{s.level}\t{s.status}")
