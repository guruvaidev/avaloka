"""Every ``sql:`` step of every breadth skill runs in DuckDB on the skill's own
generated data, returns rows, and meets the expectations its dataset module states.
A query that parses but cannot run is a failure here, not a reviewer's guess."""

from __future__ import annotations

import pytest

from avaloka.skills import sqlrun
from avaloka.skills.schema import SKILLS_ROOT, discover, load_skill, resolve

pytest.importorskip("duckdb", reason=sqlrun.INSTALL_HINT)

ALL = [load_skill(p) for p in discover(SKILLS_ROOT)]
WITH_SQL = [s for s in ALL if resolve(s).generator_resolved and any(st.kind == "sql" for st in s.steps)]


def test_every_breadth_skill_with_sql_is_covered():
    assert len(WITH_SQL) >= 90


@pytest.mark.parametrize("skill", WITH_SQL, ids=[s.id for s in WITH_SQL])
def test_sql_steps_run_on_the_generated_data(skill):
    run = sqlrun.run_sql_steps(skill)
    assert run.steps, "no sql step executed"
    problems = [f"{s.step}: {s.error}\n    {s.sql.strip()[:240]}" for s in run.failures]
    assert not problems, f"{skill.id}:\n" + "\n".join(problems)


def test_a_broken_query_is_reported_not_skipped():
    """The runner names the step and the DuckDB error; it never passes silently."""
    from dataclasses import replace
    skill = WITH_SQL[0]
    broken = replace(skill, steps=tuple(replace(st, query="SELECT nope FROM t WHERE") if st.kind == "sql" else st
                                        for st in skill.steps))
    run = sqlrun.run_sql_steps(broken)
    assert run.failures and "Error" in run.failures[0].error
