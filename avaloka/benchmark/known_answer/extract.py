"""Read a case's answer out of the analysis mission's output files.

The analysis path writes a goal analysis (labelled figures, findings, sometimes a
table), a statistical result and a data-quality record. It does not write an
``ANSWER:`` line, so the adapter has to read the answer from those files. This
module is that reader, one rule per answer shape the 39 cases use:

======================  =====================================================
shape (case kind)       where the value is read from
======================  =====================================================
num / int               the statistical result when its method is the one the
                        question names, else the one figure whose label names it
label                   the largest entry of a per-group table the mission wrote
set                     a list the mission wrote ("significant: a, b")
dict, named keys        each key from a figure label / check op, or a finding
(and ``forecast``)      sentence naming it ("Pearson r=0.852")
dict, per-group         a per-group table (``table``/``groups``) or per-period
                        figures ("2023-01 sum v") the mission wrote
test                    ``statistic`` and ``p_value``, only if the method is the
                        requested test
interval                the estimate, only if the method is an effect estimate
flag                    the flags it raised; a bare figure if it raised none
======================  =====================================================

A reader that cannot find the value says so: it returns no value and a reason, and
the run is **unparsed**, counted apart from wrong. It never guesses: a per-group
answer is never assembled from an overall figure, and a test is never filled in
from a different test's output. If the mission computed the right thing and this
module cannot see it, that is an extractor gap, and the report keeps it separate
from the cases where the mission did not compute the answer.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Optional

from .cases import Case

_NUMBER = r"[-+]?\d[\d,]*\.?\d*(?:[eE][-+]?\d+)?"

#: What a question's statistic is called in a figure label or a ``check`` op, in
#: the order they are tried ("standard deviation" before "deviation").
_STATS = (
    ("std", ("standard deviation", "std", "stdev", "sd")),
    ("median", ("median",)),
    ("mean", ("mean", "average")),
    ("sum", ("total", "sum")),
    ("count", ("how many", "count", "number of")),
)

#: Per-key aliases for named-key dict answers (the keys of the case's answer format).
_KEY_ALIASES = {
    "median": ("median",),
    "iqr": ("iqr", "interquartile"),
    "pearson": ("pearson",),
    "spearman": ("spearman",),
    "n_distinct": ("distinct", "unique"),
    "rows": ("rows",),
    "sum_v": ("sum",),
    "coef": ("coef", "coefficient"),
    "ci_lo": ("ci_lo", "ci lower", "lower"),
    "ci_hi": ("ci_hi", "ci upper", "upper"),
    "r2": ("r2", "r-squared", "r squared"),
    "rmse": ("rmse",),
    "point": ("point", "forecast"),
    "lo": ("lo", "lower"),
    "hi": ("hi", "upper"),
    "normalised_rows": ("normalised rows", "normalized rows"),
    "raw_rows": ("raw rows",),
}

#: Which statistical-result methods are the test each "test" case asks for.
_TEST_METHODS = {
    "T05": ("kendall", "mann_kendall", "mann-kendall"),
    "H01": ("welch",),
    "H02": ("chi_square", "chi2", "chi-square", "chisquare"),
    "H03": ("paired",),
    "H04": ("mann_whitney", "mannwhitney", "mann-whitney"),
}

_EFFECT_METHODS = ("ate", "treatment", "difference", "effect", "diff_in_means")
_PERIOD_FIGURE = re.compile(r"^(\d{4}-\d{2}) (?:sum|mean|median|count)\b")
_TABLE_KEYS = ("table", "tables", "groups", "by_group", "group_table")


@dataclass
class Extraction:
    value: Any = None
    unparsed: str = ""          # why no value could be read ("" when one was)
    source: str = ""            # where the value came from, for the run's meta


def _num(x: Any) -> Optional[float]:
    if isinstance(x, bool):
        return None
    if isinstance(x, (int, float)):
        return float(x)
    if isinstance(x, str):
        try:
            return float(x.strip().replace(",", ""))
        except ValueError:
            return None
    return None


def question_stat(question: str) -> Optional[str]:
    """The statistic the question asks for ("mean", "median", "std", "sum", "count"), or None."""
    q = question.lower()
    for name, words in _STATS:
        if any(re.search(rf"\b{re.escape(w)}\b", q) for w in words):
            return name
    return None


def _figure_matches(fig: dict, stat: str) -> bool:
    words = dict(_STATS)[stat]
    check = fig.get("check") or {}
    agg = str(check.get("agg") or check.get("op") or "").lower()
    if agg and (agg == stat or agg in words):
        return True
    label = str(fig.get("label") or "").lower()
    return any(re.search(rf"\b{re.escape(w)}\b", label) for w in words)


def _answer_keys(case: Case) -> list[str]:
    return re.findall(r'"([a-z_0-9]+)" \(', case.answer_format)


def _find_number_for(key: str, goal: dict, stat: dict) -> Optional[float]:
    aliases = _KEY_ALIASES.get(key, (key.replace("_", " "),))
    for fig in goal.get("figures") or []:
        label = str(fig.get("label") or "").lower()
        op = str((fig.get("check") or {}).get("op") or "").lower()
        if key == "missing_share":
            continue
        if op == key or any(a in label for a in aliases):
            n = _num(fig.get("value"))
            if n is not None:
                return n
    text = " ".join(str(f) for f in goal.get("findings") or [])
    if key == "missing_share":
        m = re.search(r"missing[^%]{0,40}\(\s*(" + _NUMBER + r")\s*%\)", text, re.I)
        return None if not m else float(m.group(1).replace(",", "")) / 100.0
    for a in aliases:
        m = re.search(rf"\b{re.escape(a)}\b[^0-9+\-]{{0,14}}({_NUMBER})", text, re.I)
        if m:
            return float(m.group(1).replace(",", "").rstrip("."))
        m = re.search(rf"({_NUMBER})\s+(?:\w+\s+)?{re.escape(a)}\b", text, re.I)      # "41 distinct values"
        if m:
            return float(m.group(1).replace(",", "").rstrip("."))
    return None


def _group_table(goal: dict) -> Optional[dict[str, float]]:
    """A per-group table the mission wrote, as {label: number}; None if there is none."""
    for key in _TABLE_KEYS:
        t = goal.get(key)
        if not t:
            continue
        if isinstance(t, dict):
            out = {str(k): _num(v) for k, v in t.items()}
        elif isinstance(t, list):
            out = {}
            for row in t:
                if isinstance(row, dict) and row:
                    vals = list(row.values())
                    out["|".join(str(v) for v in vals[:-1])] = _num(vals[-1])
                elif isinstance(row, (list, tuple)) and len(row) >= 2:
                    out["|".join(str(v) for v in row[:-1])] = _num(row[-1])
        else:
            continue
        if out and all(v is not None for v in out.values()):
            return out  # type: ignore[return-value]
    # a trend answer writes one figure per period: "2023-01 sum v"
    periods = {m.group(1): _num(f.get("value")) for f in goal.get("figures") or []
               if (m := _PERIOD_FIGURE.match(str(f.get("label") or "")))}
    if len(periods) >= 2 and all(v is not None for v in periods.values()):
        return periods  # type: ignore[return-value]
    return None


def _from_stat(case: Case, wanted: Optional[str], stat: dict) -> Optional[float]:
    method = str(stat.get("method") or "").lower()
    if wanted and method == wanted and _num(stat.get("estimate")) is not None:
        return _num(stat.get("estimate"))
    return None


def extract(case: Case, goal: dict, stat: dict, quality_codes: set[str]) -> Extraction:
    """The case's answer read from the mission's output, or the reason it could not be."""
    kind = case.kind
    figures = [f for f in goal.get("figures") or [] if _num(f.get("value")) is not None]

    if kind == "flag":
        # A bare figure with no flag is an answer, and the report must see it as one.
        if goal.get("status") == "answered" and figures and not quality_codes:
            return Extraction(_num(figures[0].get("value")), source="first figure (no flag raised)")
        return Extraction()

    if kind in ("num", "int"):
        wanted = "count" if kind == "int" else question_stat(case.question)   # an int answer is a count
        if kind == "num":
            v = _from_stat(case, wanted, stat)
            if v is not None:
                return Extraction(v, source=f"statistical_result.estimate ({wanted})")
        if wanted is None:
            if len(figures) == 1:
                return Extraction(_num(figures[0]["value"]), source="the only figure")
            return Extraction(unparsed=f"the question names no known statistic and the mission wrote "
                                       f"{len(figures)} figures")
        hits = [f for f in figures if _figure_matches(f, wanted)]
        if len(hits) == 1:
            return Extraction(_num(hits[0]["value"]), source=f"figure {hits[0].get('label')!r}")
        return Extraction(unparsed=(f"{len(hits)} figures match {wanted!r}; "
                                    f"the mission did not compute it" if not hits
                                    else f"{len(hits)} figures match {wanted!r}: ambiguous"))

    if kind == "label":
        table = _group_table(goal)
        if not table:
            return Extraction(unparsed="no per-group table in the mission output")
        return Extraction(max(table, key=lambda k: table[k]), source="largest entry of the group table")

    if kind == "set":
        text = " ".join(str(f) for f in goal.get("findings") or [])
        listed = goal.get("significant")
        if isinstance(listed, list):
            return Extraction([str(x) for x in listed], source="goal_analysis.significant")
        m = re.search(r"(?:significant|selected)[^:]*:\s*([A-Za-z0-9_, ]+)", text, re.I)
        if m:
            items = [s.strip() for s in m.group(1).split(",") if s.strip()]
            return Extraction(items, source="finding listing the significant columns")
        return Extraction(unparsed="no list of significant columns in the mission output")

    if kind == "test":
        methods = _TEST_METHODS.get(case.id, ())
        method = str(stat.get("method") or "").lower()
        if not any(m in method for m in methods):
            return Extraction(unparsed=f"the statistical result is method {method or 'none'!r}, "
                                       f"not the requested test ({'/'.join(methods)})")
        p, s = _num(stat.get("p_value", stat.get("p"))), _num(stat.get("statistic", stat.get("stat")))
        if p is None or s is None:
            return Extraction(unparsed="the requested test ran but wrote no statistic and p-value")
        return Extraction({"stat": s, "p": p}, source="statistical_result")

    if kind == "interval":
        method = str(stat.get("method") or "").lower()
        est = _num(stat.get("estimate"))
        if est is not None and any(m in method for m in _EFFECT_METHODS):
            return Extraction(est, source="statistical_result.estimate")
        return Extraction(unparsed=f"the statistical result is method {method or 'none'!r}, not an effect estimate")

    if kind in ("dict", "forecast"):
        keys = _answer_keys(case)
        if keys:
            found = {k: _find_number_for(k, goal, stat) for k in keys}
            have = {k: v for k, v in found.items() if v is not None}
            if len(have) == len(keys):
                return Extraction(have, source="named figures / findings")
            return Extraction(unparsed=f"found {len(have)} of {len(keys)} requested figures "
                                       f"(missing: {sorted(set(keys) - set(have))})")
        table = _group_table(goal)
        if table:
            return Extraction(table, source="per-group table")
        return Extraction(unparsed="no per-group table in the mission output")

    return Extraction(unparsed=f"no extractor for answer kind {kind!r}")
