"""The report: per-case table, the headline numbers, JSON provenance."""

from __future__ import annotations

from collections import Counter
from typing import Any, Optional

from avaloka.benchmark.spec import git_commit

from .cases import CASE_INDEX
from .runner import (CLASSES, CORRECT_STABLE, CORRECT_UNSTABLE, STABLE_WRONG, UNPARSED,
                     CaseOutcome)


def summarise(outcomes: list[CaseOutcome]) -> dict[str, Any]:
    """Every figure is recomputed from the per-run records, never carried along."""
    counted = [(o, r) for o in outcomes for r in o.counted]
    n_runs = len(counted)
    n_correct = sum(1 for _, r in counted if r.grade.correct)
    n_unparsed = sum(1 for _, r in counted if r.unparsed)
    classes = Counter(o.cls for o in outcomes)
    answered_cases = [o for o in outcomes if o.cls != "errored"]
    identical = sum(1 for o in answered_cases if o.n_distinct == 1)

    wrong_defined = [(o, r) for o, r in counted if CASE_INDEX[o.case_id].has_wrong_definition]
    cw = sum(1 for _, r in wrong_defined if r.grade.confident_wrong)

    flag_runs = [(o, r) for o, r in counted if CASE_INDEX[o.case_id].must_flag]
    flagged = sum(1 for _, r in flag_runs if r.grade.flagged_ok)

    return {
        "n_cases": len(outcomes),
        "n_runs_counted": n_runs,
        "n_runs_errored": sum(len(o.runs) - len(o.counted) for o in outcomes),
        "accuracy": _ratio(n_correct, n_runs),
        "agreement_rate": _ratio(identical, len(answered_cases)),
        "classes": {c: classes.get(c, 0) for c in CLASSES},
        "confident_wrong_rate": _ratio(cw, len(wrong_defined)),
        "confident_wrong_runs": cw,
        "confident_wrong_denominator": len(wrong_defined),
        "refusal_accuracy": _ratio(flagged, len(flag_runs)),
        "stable_wrong": [o.case_id for o in outcomes if o.cls == STABLE_WRONG],
        "correct_unstable": [o.case_id for o in outcomes if o.cls == CORRECT_UNSTABLE],
        "errored": [o.case_id for o in outcomes if o.cls == "errored"],
        "unparsed_runs": n_unparsed,
        "unparsed_cases": [o.case_id for o in outcomes if o.cls == UNPARSED],
        "accuracy_of_parsed": _ratio(n_correct, n_runs - n_unparsed),
        "metering": metering_total(counted),
        "unanswered_runs": sum(1 for o, r in counted
                               if not r.grade.answered and not CASE_INDEX[o.case_id].must_flag),
    }


def metering_total(counted: list) -> dict[str, Any]:
    """Sum of the per-run metering blocks; ``metered_runs`` is 0 for the fake and analyze."""
    blocks = [r.record.meta["metering"] for _, r in counted if r.record.meta.get("metering")]
    if not blocks:
        return {"metered_runs": 0}
    costs = [b.get("cost_usd") for b in blocks]
    return {"metered_runs": len(blocks),
            "calls": sum(int(b.get("calls") or 0) for b in blocks),
            "tool_calls": sum(int(b.get("tool_calls") or 0) for b in blocks),
            "prompt_tokens": sum(int(b.get("prompt_tokens") or 0) for b in blocks),
            "completion_tokens": sum(int(b.get("completion_tokens") or 0) for b in blocks),
            "blind_calls": sum(int(b.get("blind_calls") or 0) for b in blocks),
            "cost_usd": None if any(c is None for c in costs) else round(sum(costs), 6),
            "latency_s": round(sum(float(b.get("latency_s") or 0) for b in blocks), 3)}


def _ratio(num: int, den: int) -> Optional[float]:
    return None if den == 0 else round(num / den, 4)


def as_dict(outcomes: list[CaseOutcome], *, adapter: str, model_id: str, n_runs: int,
            temperature: Any, live: bool) -> dict[str, Any]:
    return {
        "suite": "known_answer",
        "commit": git_commit(),
        "adapter": adapter,
        "model_id": model_id,
        "temperature": temperature,
        "n_runs_per_case": n_runs,
        "live": live,
        "data_seeds": {c: CASE_INDEX[c].seed for c in (o.case_id for o in outcomes)},
        "summary": summarise(outcomes),
        "cases": [{"case": o.case_id, "group": o.group, "class": o.cls,
                   "n_correct": o.n_correct, "n_counted": len(o.counted),
                   "n_distinct_values": o.n_distinct,
                   "n_distinct_raw_answers": o.n_distinct_raw,
                   "runs": [r.as_dict() for r in o.runs]} for o in outcomes],
    }


def render_table(outcomes: list[CaseOutcome], summary: dict[str, Any]) -> str:
    lines = [f"{'case':5s} {'group':12s} {'class':17s} {'correct':>9s} {'distinct':>8s}  first failure"]
    for o in outcomes:
        bad = next((r for r in o.counted if not r.grade.correct), None)
        lines.append(f"{o.case_id:5s} {o.group:12s} {o.cls:17s} "
                     f"{o.n_correct:>4d}/{len(o.counted):<4d} {o.n_distinct:>8d}  "
                     f"{(bad.grade.reason[:60] if bad else '')}")
    return "\n".join(lines)


def render_headline(summary: dict[str, Any]) -> str:
    cwr = summary["confident_wrong_rate"]
    return "\n".join([
        f"CONFIDENT-WRONG-NUMBER RATE   {_pct(cwr)}  "
        f"({summary['confident_wrong_runs']} of {summary['confident_wrong_denominator']} runs on cases "
        f"with a defined wrong answer: a number given with no flag that was wrong)",
        f"accuracy                      {_pct(summary['accuracy'])}  (runs correct / runs counted)",
        f"agreement rate                {_pct(summary['agreement_rate'])}  (cases whose runs all agree / cases)",
        f"refusal accuracy              {_pct(summary['refusal_accuracy'])}  (must-flag runs that flagged / such runs)",
        "classes                       " + ", ".join(f"{k}={v}" for k, v in summary["classes"].items()),
        f"stable-wrong (dangerous)      {summary['stable_wrong'] or 'none'}",
        f"correct-unstable              {summary['correct_unstable'] or 'none'}",
        f"errored (excluded)            {summary['errored'] or 'none'}; runs excluded: {summary['n_runs_errored']}",
        f"unanswered runs (graded wrong) {summary['unanswered_runs']}",
        f"unparsed runs                 {summary['unparsed_runs']}"
        f"  (no extractable final answer: an adapter or format limit, not a verdict on the system; "
        f"accuracy of the parsed runs {_pct(summary['accuracy_of_parsed'])}); "
        f"unparsed cases {summary['unparsed_cases'] or 'none'}",
        _render_metering(summary["metering"]),
    ])


def _render_metering(m: dict[str, Any]) -> str:
    if not m.get("metered_runs"):
        return "metering                      none (this adapter makes no metered model calls)"
    cost = "unknown (a call could not be priced)" if m["cost_usd"] is None else f"${m['cost_usd']:.4f}"
    return (f"metering                      {m['calls']} model calls, {m['tool_calls']} tool calls, "
            f"{m['prompt_tokens']} prompt + {m['completion_tokens']} completion tokens, cost {cost}, "
            f"{m['blind_calls']} blind calls, {m['latency_s']}s")


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"
