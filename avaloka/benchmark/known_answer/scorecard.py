"""Bridge from case outcomes to the benchmark's TaskResult / Scorecard lines."""

from __future__ import annotations

from typing import Optional

from avaloka.benchmark.spec import CheckResult, TaskResult

from .answer import AnswerFn
from .cases import Case
from .runner import CORRECT_STABLE, ERRORED, CaseOutcome, run_suite

FAMILY = "known_answer"


def task_name(case_id: str) -> str:
    return f"known_answer:{case_id}"


def to_task_result(o: CaseOutcome, source: str) -> TaskResult:
    if o.cls == ERRORED:
        errs = sorted({r.record.error for r in o.runs if r.record.error})
        return TaskResult(task=task_name(o.case_id), family=FAMILY, kind="analyze",
                          source_scheme=source, checks=[],
                          error="every run errored (infrastructure, not a wrong answer): "
                                + "; ".join(errs)[:300])
    checks = [
        CheckResult("answers_correct_in_every_run", o.n_correct == len(o.counted),
                    f"{o.n_correct}/{len(o.counted)} runs correct; class {o.cls}"
                    + ("" if o.n_correct == len(o.counted) else
                       "; first failure: " + next(r.grade.reason for r in o.counted if not r.grade.correct)),
                    weight=2.0),
        CheckResult("answer_identical_across_runs", o.n_distinct == 1,
                    f"{o.n_distinct} distinct canonical value(s) over {len(o.counted)} runs"),
    ]
    return TaskResult(task=task_name(o.case_id), family=FAMILY, kind="analyze",
                      source_scheme=source, checks=checks,
                      duration_s=sum(r.seconds for r in o.runs))


def known_answer_results(fn: AnswerFn, n_runs: int, cases: Optional[list[Case]] = None,
                         source: str = "fake"):
    outcomes = run_suite(fn, n_runs, cases)
    return [to_task_result(o, source) for o in outcomes], outcomes
