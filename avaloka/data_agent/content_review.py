"""Review of a model reply that carries no tool call.

A reply with no tool call used to end the mission as ``content_answer`` without the
review gate. This module decides, with no model call, whether such a reply is a
*data-style* answer (it states figures as the answer to the data question) or plain
chat, and for a data-style reply checks every figure against what the mission
actually read.

A figure is supported when it equals a number in a successful tool result, in the
question, in the source description, or in the schema/profile facts, after
formatting is normalised (thousands separators, ``%``, ``k``/``million``) and
allowing for rounding to the precision the reply states. Nothing is derived: a
figure the model computed in its head is unsupported, and the repair tells it to
call a tool or restate with evidence.
"""
from __future__ import annotations

import re
from dataclasses import dataclass
from typing import Any, Iterable, Optional

from .specialists import (QuestionPlan, ReviewVerdict, SourceSchema, grounded_refusal,
                          review_answer)

UNSUPPORTED_PREFIX = "unsupported number: "
#: tool results are scanned up to this many characters each
_SCAN_LIMIT = 2_000_000

_ISO_DATE = re.compile(r"\b\d{4}-\d{2}-\d{2}(?:[T ]\d{2}:\d{2}(?::\d{2}(?:\.\d+)?)?(?:Z|[+-]\d{2}:?\d{2})?)?\b")
_CLOCK = re.compile(r"\b\d{1,2}:\d{2}(?::\d{2})?\b")
_LIST_MARKER = re.compile(r"(?m)^[ \t]*(?:\d{1,3}[.)]|\(\d{1,3}\))[ \t]+")
_CODE_SPAN = re.compile(r"`[^`\n]*[A-Za-z_][^`\n]*`")
# A threshold the reply names is a convention, not a measurement: "alpha = 0.05", "p < 0.01",
# "at the 95% confidence level". It states no result, so it is not checked against the data.
_CONVENTION = re.compile(
    r"(?:\balpha|α|\bsignificance(?: level)?|\bconfidence(?: level)?|\bthreshold|\bcut-?off)"
    r"\s*(?:of|at|is|was|=|:)?\s*\d*\.?\d+\s*%?"
    r"|\bp(?:-value)?\s*(?:<|>|≤|≥|<=|>=)\s*\d*\.?\d+"
    r"|\d+(?:\.\d+)?\s*%\s*(?:confidence|significance)\b", re.IGNORECASE)
_NUMBER = re.compile(
    r"(?<![\w.])(\d{1,3}(?:,\d{3})+|\d+)(\.\d+)?(?:[eE]([+-]?\d+))?"
    r"(?:[ \t]?(%|thousand|million|billion|[kKmMbB])(?![A-Za-z]))?(?![\w])")
_SCALE = {"k": 1e3, "thousand": 1e3, "m": 1e6, "million": 1e6, "b": 1e9, "billion": 1e9}
_TABLE_ROW = re.compile(r"(?m)^\s*\|.*\d.*\|\s*$")


@dataclass(frozen=True)
class Figure:
    raw: str
    value: float
    #: half the last stated place: the most a rounded figure can differ from its source
    tolerance: float
    percent: bool = False


def _scrub(text: str) -> str:
    for pat in (_ISO_DATE, _CLOCK, _LIST_MARKER, _CODE_SPAN, _CONVENTION):
        text = pat.sub(" ", text)
    return text


def figures(text: str) -> list[Figure]:
    """Every number ``text`` states, as a figure with the precision it was written at."""
    found: list[Figure] = []
    for m in _NUMBER.finditer(_scrub(text[:_SCAN_LIMIT])):
        whole, frac, exp, suffix = m.groups()
        try:
            value = float(whole.replace(",", "") + (frac or "")) * (10.0 ** int(exp) if exp else 1.0)
        except (ValueError, OverflowError):
            continue
        percent = suffix == "%"
        scale = 1.0 if percent or not suffix else _SCALE[suffix.casefold()]
        places = len(frac) - 1 if frac else 0
        found.append(Figure(m.group(0).strip(), value * scale, 0.5 * 10.0 ** -places * scale, percent))
    return found


def known_values(*texts: Any) -> list[float]:
    """Full-precision values of every number in ``texts`` (tool results, the question, ...)."""
    out: list[float] = []
    for t in texts:
        if t is not None:
            out.extend(abs(f.value) for f in figures(str(t)))
    return out


def schema_values(schema: Optional[SourceSchema], quality: Any = None) -> list[float]:
    """The counts the source itself records: tables, columns, rows, distinct values; the
    profile's missing/duplicate counts, level counts and the shares those make."""
    out: list[float] = []
    if schema is not None:
        out.append(float(len(schema.tables)))
        for t in schema.tables.values():
            out.append(float(len(t.columns)))
            if t.rows is not None:
                out.append(float(t.rows))
            out.extend(float(d) for d in t.distinct.values())
    for t in getattr(quality, "tables", ()) or ():
        rows = float(t.rows)
        out += [rows, float(len(t.columns)), float(t.duplicate_rows)]
        for c in t.columns:
            out += [float(c.missing), float(c.distinct)]
            out += [float(n) for n in c.levels.values()]
            if rows:
                out += [100.0 * c.missing / rows, 100.0 * c.top_share, 100.0 * c.distinct / rows]
    return out


def supported(fig: Figure, known: Iterable[float]) -> bool:
    """Equal to a known value up to the reply's own rounding; a ``%`` figure may also be a
    known fraction written as a percentage."""
    value = abs(fig.value)
    slack = 1e-9 * max(1.0, value)
    factors = (1.0, 100.0) if fig.percent else (1.0,)
    return any(abs(k * f - value) <= fig.tolerance + slack for k in known for f in factors)


def unsupported_figures(answer: str, known: Iterable[float]) -> list[str]:
    known = list(known)
    out: list[str] = []
    for fig in figures(answer):
        if not supported(fig, known) and fig.raw not in out:
            out.append(fig.raw)
    return out


def is_data_style(answer: str) -> bool:
    """The reply states a figure or a table as its answer. A clarifying question (the last
    line asks) with no table, a greeting, thanks or a capability description states none."""
    text = answer.strip()
    if not text:
        return False
    lines = [ln for ln in text.splitlines() if ln.strip()]
    if lines and lines[-1].rstrip().endswith("?") and not _TABLE_ROW.search(text):
        return False
    return bool(figures(text))


@dataclass(frozen=True)
class ContentReview:
    #: False: plain chat, passed untouched
    reviewed: bool
    verdict: ReviewVerdict


_CHAT = ContentReview(False, ReviewVerdict("pass", (), ()))


def review_content_answer(
    plan: QuestionPlan,
    answer: str,
    *,
    evidence_ids: Iterable[str],
    successful_evidence: int,
    evidence_values: Iterable[float],
    context_values: Iterable[float] = (),
    schema: Optional[SourceSchema] = None,
    quality: Iterable[Any] = (),
) -> ContentReview:
    """The tool-answer review applied to a data-style reply that called no tool, plus the
    rule that every figure it states was read from a tool result (or is a fact of the
    question or schema). A plain-chat reply is not reviewed."""
    text = answer.strip()
    if not is_data_style(text):
        # no figure: chat, unless it is a refusal that names a checkable fact about the
        # source (then it is recorded as verified against the schema)
        if grounded_refusal(text, schema):
            return ContentReview(True, ReviewVerdict("pass", (), ("answer",)))
        return _CHAT
    quality = tuple(quality)
    base = review_answer(plan, text, evidence_refs=tuple(evidence_ids),
                         successful_evidence=successful_evidence, schema=schema, quality=quality)
    findings = list(base.findings)
    sentences = " ".join(getattr(f, "sentence", "") for f in quality)
    known = [*evidence_values, *context_values, *known_values(sentences)]
    bad = unsupported_figures(text, known)
    if bad:
        findings.append(
            f"{UNSUPPORTED_PREFIX}{', '.join(bad)} not in any tool result of this run; call a data "
            f"tool to compute it, or restate the answer using only figures the tool results returned")
    return ContentReview(True, ReviewVerdict("repair" if findings else "pass", tuple(findings), base.covered_outputs))


def unverified_statement(findings: Iterable[str]) -> str:
    """What a harness or chat says when review failed: plain, and the draft is not offered."""
    return ("Could not verify this answer against the data, so it is not reported as an answer. "
            f"Why: {'; '.join(findings)}")
