"""trend: a first or last period the data covers only partly is left out, and the report says so.

Before this, a file that ended on the fifth of a month compared a full first
month with five days of the last one and reported a large fall, stamped pass.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import avaloka.recipes.library as lib
from avaloka.recipes import Intent, Verdict
from avaloka.recipes.library.trend import trim_edges
from avaloka.recipes.run import load_and_run

INTENT = Intent("q", "trend", {"measure": "revenue", "time": "date", "grain": "month"}, 1.0, "fixture")


def _rows(start: str, end: str, per_day: float = 100.0) -> pd.DataFrame:
    days = pd.date_range(start, end, freq="D")
    return pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "revenue": per_day,
                         "region": np.where(days.day % 2 == 0, "a", "b")})


def _run(df, intent=INTENT):
    return load_and_run(lib.TREND, intent, df)


def test_a_file_that_ends_on_the_fifth_does_not_report_a_fall():
    result = _run(_rows("2024-01-01", "2024-07-05"))
    ev = result.evidence.tree["periods"]
    assert result.verdict is Verdict.QUALIFIED
    assert ev["dropped"]["value"] == 1 and ev["count"]["value"] == 6
    # six complete months of a flat 100 a day: no big move, and the last month is January..June's size
    assert abs(ev["change"]["value"]) < 400
    assert [c["text"] for c in result.report["caveats"]] == [
        "The first or last period is only partly covered by the data and was left out, so a part period "
        "is not read as a rise or a fall."]
    assert any("partly covered" in b["so_what"] for b in result.report["headline"]["bullets"])


def test_a_file_that_starts_mid_month_drops_the_first_period_too():
    result = _run(_rows("2024-01-20", "2024-07-31"))
    ev = result.evidence.tree["periods"]
    assert ev["dropped"]["value"] == 1 and ev["count"]["value"] == 6


def test_whole_months_are_not_touched_and_pass():
    result = _run(_rows("2024-01-01", "2024-06-30"))
    assert result.verdict is Verdict.PASS
    assert result.evidence.tree["periods"]["dropped"]["value"] == 0
    assert result.evidence.tree["periods"]["count"]["value"] == 6


def test_too_few_complete_periods_is_refused_not_padded_with_a_partial_one():
    result = _run(_rows("2024-01-01", "2024-04-10"))   # Jan, Feb, Mar whole; April is ten days
    assert result.verdict is Verdict.REFUSE and result.reason == "insufficient_periods"


def test_the_split_by_a_dimension_loses_the_same_periods():
    intent = Intent("q", "trend", {**INTENT.params, "dimension": "region"}, 1.0, "fixture")
    result = _run(_rows("2024-01-01", "2024-07-05"), intent)
    labels = {r[0] for r in result.evidence.tables["periods_by"]["rows"]}
    assert "2024-07" not in labels and "2024-06" in labels


def test_the_notebook_carries_the_trim():
    result = _run(_rows("2024-01-01", "2024-07-05"))
    src = "\n".join("".join(c["source"]) for c in result.notebook["cells"])
    assert "trim_edges" in src and "SQL_SPAN" in src


@pytest.mark.parametrize("grain, data_grain, last, dropped", [
    ("month", "day", "2024-07-05", 1),
    ("month", "day", "2024-07-31", 0),
    ("month", "month", "2024-07-01", 0),   # monthly rows cannot cover a month partly
    ("quarter", "day", "2024-08-15", 1),
    ("week", "day", "2024-07-03", 1),       # a Wednesday: the week's Thursday to Sunday are missing
    ("week", "day", "2024-07-07", 0),       # a Sunday closes the week
    ("day", "day", "2024-07-05", 0),
])
def test_trim_edges_decides_by_the_grain_of_the_data(grain, data_grain, last, dropped):
    first = "2024-01-01"
    periods = pd.DataFrame({"period": pd.date_range(first, last, freq={"month": "MS", "quarter": "QS", "week": "W-MON", "day": "D"}[grain]),
                            "value": 1.0})
    kept, n = trim_edges(periods, pd.Timestamp(first), pd.Timestamp(last), grain, data_grain)
    assert n == dropped and len(kept) == len(periods) - dropped
