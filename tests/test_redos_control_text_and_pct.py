"""CodeQL polynomial-ReDoS alerts on planner.py and visualization_agent.py (1.0.1).

Two kinds of check per pattern: the rewritten regex accepts exactly what the
old one did on ordinary inputs (the old pattern is kept here as the oracle),
and the adversarial input CodeQL described finishes in linear time.
"""
from __future__ import annotations

import re
import time

import pytest

from app.agents import visualization_agent as viz
from app.agents.planner import parse_selected_sample_from_control_text

BUDGET_S = 0.2
N = 50_000

# ---------------------------------------------------------------- planner.py:747/749
_OLD_USE = re.compile(r"use\s+sample\s*:?\s*([a-zA-Z0-9_\-\.]+)", re.IGNORECASE)
_OLD_SWITCH = re.compile(r"switch\s+to\s+sample\s*:?\s*([a-zA-Z0-9_\-\.]+)", re.IGNORECASE)


def _old_parse(text):
    t = (text or "").strip()
    if not t:
        return None
    m = _OLD_USE.fullmatch(t) or _OLD_SWITCH.fullmatch(t)
    return m.group(1).strip() if m else None


@pytest.mark.parametrize("text", [
    "use sample foo", "use sample: foo", "Use Sample :  bar-1.2_x", "USE  SAMPLE:x",
    "use sample\t:\tq", "switch to sample baz", "switch to sample: q", "Switch   To Sample :z9",
    "use samples foo", "use sample", "use sample foo bar", "use sample: ", "use entire dataset",
    "switch to portfolio samples", "", None, "  use sample  spaced  ", "use sample:a:b",
])
def test_control_text_parse_unchanged(text):
    assert parse_selected_sample_from_control_text(text) == _old_parse(text)


@pytest.mark.parametrize("prefix", ["use sample", "switch to sample"])
def test_control_text_long_blank_run_is_linear(prefix):
    text = prefix + " " * N  # CodeQL: "many repetitions of ' '"; the old regex ran for minutes
    t0 = time.perf_counter()
    assert parse_selected_sample_from_control_text(text) is None
    assert time.perf_counter() - t0 < BUDGET_S


# --------------------------------------------------- visualization_agent.py:1921/1933/2375
_OLD_PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")


@pytest.mark.parametrize("text", [
    "33.5% of rows", "about 12 % and 7.25%", "100%", ".5%", "1.2.5%", "x12.5%", "no pct here 42",
    "0.5%%", "1,234.5%", "12a3%", "5 % 6% 7.0 %", "%5", "", "−0.65 skewness, 48% nulls",
])
def test_pct_matches_unchanged(text):
    assert [m.group(1) for m in viz._PCT_RE.finditer(text)] == [m.group(1) for m in _OLD_PCT.finditer(text)]


def test_pct_long_digit_run_is_linear():
    t0 = time.perf_counter()
    assert list(viz._PCT_RE.finditer("0" * N)) == []  # old: ~4 s at 10k, quadratic
    assert time.perf_counter() - t0 < BUDGET_S


def test_num_long_digit_run_is_linear():
    # Flagged at the same sites but already linear: the (?<![\w.]) lookbehind
    # gives a digit run one start. Pinned so a later edit cannot lose that.
    t0 = time.perf_counter()
    assert len(list(viz._NUM_RE.finditer("0" * N))) == 1
    assert list(viz._NUM_RE.finditer("0" * N + "%")) == []
    assert time.perf_counter() - t0 < BUDGET_S
