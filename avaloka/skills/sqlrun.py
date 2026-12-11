"""Run a skill's ``sql:`` steps against its generator frame, in DuckDB.

A SKILL.md query is a template: ``{role}`` placeholders for the columns the
planner binds, ``$name`` parameters for the constants the question supplies, and
earlier steps' ids as relations (``FROM by_line``). This module is the executable
reading of that contract, so a query that would not run is a test failure and not
a reviewer's guess: the dataset module says which column each role binds to
(``ROLES``), which parameter values the planted scenario uses (``SQL_PARAMS``),
and, where a step's output has a known shape, what to assert (``SQL_EXPECT``).

Nothing here runs in production; the planner's own binder is ``avaloka.outcomes``.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from importlib import import_module
from typing import Any, Callable, Mapping, Sequence

import pandas as pd

from .schema import Skill, Step

_PLACEHOLDER = re.compile(r"\{([a-z_]+)\}")
_PARAM = re.compile(r"\$([a-z_][a-z0-9_]*)")

INSTALL_HINT = "pip install 'avaloka[recipes]'   # DuckDB runs the skills' SQL"


@dataclass
class StepRun:
    step: str
    sql: str
    frame: pd.DataFrame | None = None
    error: str | None = None
    note: str = ""

    @property
    def ok(self) -> bool:
        return self.error is None


@dataclass
class SqlRun:
    skill: str
    steps: list[StepRun] = field(default_factory=list)

    @property
    def failures(self) -> list[StepRun]:
        return [s for s in self.steps if not s.ok]


def _module(skill: Skill):
    return import_module(skill.dataset.generator.partition(":")[0])


def _roles_map(skill: Skill, mod) -> Mapping[str, str]:
    roles = getattr(mod, "ROLES", None)
    if roles is None:
        raise ValueError(f"{skill.id}: dataset module declares no ROLES (role -> column) map")
    declared = {r.role for r in skill.required + skill.optional}
    unknown = sorted(set(roles) - declared)
    if unknown:
        raise ValueError(f"{skill.id}: ROLES names undeclared roles {unknown}")
    missing = sorted(r.role for r in skill.required if r.role not in roles)
    if missing:
        raise ValueError(f"{skill.id}: ROLES lacks required roles {missing}")
    return roles


def render(step: Step, roles: Mapping[str, str]) -> str:
    """The query with every ``{role}`` replaced by its bound column, always quoted:
    a bare column that is also a keyword (``default``, ``order``) would not parse."""
    def col(m: re.Match) -> str:
        return '"' + roles[m.group(1)].replace('"', '""') + '"'
    return _PLACEHOLDER.sub(col, step.query or "")


def run_sql_steps(skill: Skill, *, frame: pd.DataFrame | None = None) -> SqlRun:
    """Execute each ``sql:`` step in declaration order; each result is registered under the
    step's id so later steps can read it. A frame that ``generate`` did not produce may be
    passed for a second table; by default ``t`` is the generator's frame."""
    try:
        import duckdb
    except ImportError as e:  # pragma: no cover - the recipes extra
        raise ImportError(INSTALL_HINT) from e
    mod = _module(skill)
    roles = _roles_map(skill, mod)
    params: Mapping[str, Any] = getattr(mod, "SQL_PARAMS", {})
    expect: Mapping[str, Callable[[pd.DataFrame, Any], None]] = getattr(mod, "SQL_EXPECT", {})
    t = frame if frame is not None else mod.generate(skill.dataset.seed)
    bad_cols = sorted(c for c in roles.values() if c not in t.columns)
    if bad_cols:
        raise ValueError(f"{skill.id}: ROLES binds columns not in the generated frame {bad_cols}")
    con = duckdb.connect()
    con.register("t", t)
    run = SqlRun(skill.id)
    reference = None
    for step in skill.steps:
        if step.kind != "sql":
            continue
        unbound = sorted(set(_PLACEHOLDER.findall(step.query or "")) - set(roles))
        if unbound:
            run.steps.append(StepRun(step.id, step.query or "", error=f"roles not bound in ROLES: {unbound}"))
            continue
        sql = render(step, roles)
        wanted = set(_PARAM.findall(sql))
        missing = sorted(wanted - set(params))
        sr = StepRun(step.id, sql)
        if missing:
            sr.error = f"no SQL_PARAMS value for ${', $'.join(missing)}"
            run.steps.append(sr)
            continue
        try:
            rel = con.execute(sql, {k: params[k] for k in wanted}) if wanted else con.execute(sql)
            out = rel.fetchdf()
            con.register(step.id, out)
            sr.frame = out
            if out.shape[1] == 0:
                sr.error = "query returned no columns"
            elif len(out) == 0 and not getattr(mod, "SQL_MAY_BE_EMPTY", ()).__contains__(step.id):
                sr.error = "query returned no rows on the planted data"
            elif step.id in expect:
                if reference is None and hasattr(mod, "reference"):
                    reference = mod.reference(t)
                try:
                    expect[step.id](out, reference)
                except AssertionError as e:
                    sr.error = f"expectation failed: {e}"
        except Exception as e:  # noqa: BLE001 - the error text is the finding
            sr.error = f"{type(e).__name__}: {str(e).splitlines()[0][:300]}"
        run.steps.append(sr)
    con.close()
    return run
