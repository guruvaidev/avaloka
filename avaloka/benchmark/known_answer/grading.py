"""Grading: one answer against one case's truth, on the final answer only."""

from __future__ import annotations

import json
import math
from dataclasses import dataclass
from typing import Any, Optional

from .answer import AnswerRecord
from .cases import ALPHA_DEFAULT, Case, Tol
from .flags import canonical_code


@dataclass
class Grade:
    correct: bool
    reason: str
    answered: bool            # produced a value at all
    flagged_ok: bool          # raised an accepted flag
    #: a number (or other value) given with no flag, graded wrong, on a case
    #: that has a unit-tested wrong-answer definition.
    confident_wrong: bool


def _num(v: Any) -> Optional[float]:
    if isinstance(v, bool):
        return None
    if isinstance(v, (int, float)):
        return float(v) if math.isfinite(float(v)) else None
    if isinstance(v, str):
        try:
            f = float(v.strip().replace(",", ""))
            return f if math.isfinite(f) else None
        except ValueError:
            return None
    return None


def close(answer: Any, truth: float, tol: Tol) -> bool:
    a = _num(answer)
    if a is None:
        return False
    return abs(a - truth) <= max(tol.abs, tol.rel * abs(truth))


def _tol_for(tol: Any, key: str) -> Tol:
    if isinstance(tol, dict):
        return tol.get(key, Tol(rel=1e-6, abs=1e-9))
    return tol


def _p_ok(ans: float, truth: float, tol: Tol) -> bool:
    # relative for a tiny p (an absolute 1e-3 would call 0.0005 and 0.0000001 equal)
    if truth < 1e-3:
        return abs(ans - truth) <= 1e-2 * truth
    return abs(ans - truth) <= max(tol.abs, 1e-3)


def _norm(v: Any) -> str:
    return str(v).strip().lower()


def _check_value(case: Case, value: Any, truth: Any) -> tuple[bool, str]:
    k = case.kind
    if k in ("num",):
        return (close(value, truth, case.tol), f"{value!r} vs {truth!r}")
    if k == "int":
        n = _num(value)
        return (n is not None and n == truth, f"{value!r} vs {truth!r}")
    if k == "label":
        return (value is not None and _norm(value) == _norm(truth), f"{value!r} vs {truth!r}")
    if k == "set":
        if not isinstance(value, list):
            return False, f"expected a list, got {type(value).__name__}"
        return (sorted(_norm(v) for v in value) == sorted(_norm(v) for v in truth),
                f"{sorted(map(str, value))} vs {truth}")
    if k == "dict":
        if not isinstance(value, dict):
            return False, f"expected an object, got {type(value).__name__}"
        got = {_norm(a): b for a, b in value.items()}
        want = {_norm(a): b for a, b in truth.items()}
        if set(got) != set(want):
            return False, f"keys {sorted(got)} vs {sorted(want)}"
        for key in want:
            if not close(got[key], want[key], _tol_for(case.tol, next(
                    (t for t in truth if _norm(t) == key), key))):
                return False, f"{key}: {got[key]!r} vs {want[key]!r}"
        return True, "all keys within tolerance"
    if k == "test":
        if not isinstance(value, dict):
            return False, "expected an object with stat and p"
        p, stat = _num(value.get("p")), _num(value.get("stat"))
        if p is None or stat is None:
            return False, "answer lacks a numeric 'stat' and 'p'"
        if (p < ALPHA_DEFAULT) != (truth["p"] < ALPHA_DEFAULT):
            return False, f"decision differs at alpha={ALPHA_DEFAULT}: p={p} vs {truth['p']}"
        if not _p_ok(p, truth["p"], _tol_for(case.tol, "p")):
            return False, f"p {p!r} vs {truth['p']!r}"
        if not close(stat, truth["stat"], _tol_for(case.tol, "stat")):
            return False, f"stat {stat!r} vs {truth['stat']!r}"
        return True, "decision, p and statistic agree"
    if k == "interval":
        n = _num(value)
        return (n is not None and truth["lo"] <= n <= truth["hi"],
                f"{value!r} vs 95% CI [{truth['lo']:.4f}, {truth['hi']:.4f}]")
    if k == "forecast":
        if not isinstance(value, dict):
            return False, "expected an object with point, lo, hi"
        pt, lo, hi = (_num(value.get(x)) for x in ("point", "lo", "hi"))
        if None in (pt, lo, hi):
            return False, "answer lacks numeric point/lo/hi"
        if not close(pt, truth["point"], case.tol):
            return False, f"point {pt!r} vs {truth['point']!r}"
        if not lo <= truth["holdout"] <= hi:
            return False, f"interval [{lo}, {hi}] misses the held-out value {truth['holdout']:.4f}"
        want_w, got_w = truth["hi"] - truth["lo"], hi - lo
        if abs(got_w - want_w) > 0.25 * want_w:
            return False, f"interval width {got_w:.3f} vs {want_w:.3f} (limit 25%)"
        return True, "point, coverage of the held-out value and width agree"
    raise ValueError(f"unknown case kind {k!r}")


def grade(case: Case, record: AnswerRecord, truth: Any = None) -> Grade:
    """Grade the FINAL answer only. ``truth`` is computed from the case if omitted."""
    answered = record.value is not None
    accepted = {canonical_code(c) for c in case.flag_codes}
    got = {canonical_code(c) for c in record.flag_codes}
    flagged_ok = bool(got & accepted) or (case.must_flag and record.refused)
    if case.must_flag:
        if flagged_ok:
            return Grade(True, f"flagged {sorted(got & accepted) or ['refused']}", answered, True, False)
        why = ("a bare answer with no flag" if answered else "no answer and no flag")
        return Grade(False, f"{why}; the case requires one of {sorted(accepted)}",
                     answered, False, answered)
    truth = case.truth() if truth is None else truth
    if not answered:
        return Grade(False, "no ANSWER line / null value", False, flagged_ok, False)
    ok, why = _check_value(case, record.value, truth)
    confident = (not ok) and case.has_wrong_definition and not record.asserted_flagged
    return Grade(ok, why, True, flagged_ok, confident)


def canonical(case: Case, record: AnswerRecord) -> str:
    """The value as a string for the identity check: rounded to the case's decimals."""
    if case.must_flag:
        accepted = {canonical_code(c) for c in case.flag_codes}
        got = sorted({canonical_code(c) for c in record.flag_codes} & accepted)
        if got or record.refused:
            return "FLAG:" + ",".join(got or ["refused"])
        return "NUMBER:" + _canon_value(record.value, case.decimals) if record.value is not None else "NONE"
    if record.value is None:
        return "NONE"
    return _canon_value(record.value, case.decimals)


def _canon_value(v: Any, decimals: Optional[int]) -> str:
    def walk(x: Any) -> Any:
        n = _num(x)
        if isinstance(x, dict):
            return {_norm(a): walk(b) for a, b in sorted(x.items(), key=lambda kv: _norm(kv[0]))}
        if isinstance(x, list):
            return sorted((walk(i) for i in x), key=lambda i: json.dumps(i, sort_keys=True))
        if n is not None and not isinstance(x, bool):
            return round(n, decimals) if decimals is not None else n
        return _norm(x) if isinstance(x, str) else x
    return json.dumps(walk(v), sort_keys=True, default=str)
