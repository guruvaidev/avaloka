"""compare_periods: a previous window the data covers only partly is refused, not compared.

Before this, a file that began on the 20th of January compared a whole
February with twelve days of January and reported a rise of 140 percent.
"""

from __future__ import annotations

import pandas as pd
import pytest

import avaloka.recipes.library as lib
from avaloka.recipes import Intent, Verdict
from avaloka.recipes.run import load_and_run


def _rows(start: str, end: str, freq: str = "D") -> pd.DataFrame:
    days = pd.date_range(start, end, freq=freq)
    return pd.DataFrame({"date": days.strftime("%Y-%m-%d"), "revenue": 100.0})


def _run(df, window="last_period"):
    intent = Intent("q", "compare_periods", {"measure": "revenue", "time": "date", "window": window}, 1.0, "fixture")
    return load_and_run(lib.COMPARE_PERIODS, intent, df)


def test_a_file_that_starts_mid_month_does_not_compare_a_short_month_with_a_whole_one():
    result = _run(_rows("2024-01-20", "2024-02-29"))
    assert result.verdict is Verdict.REFUSE and result.reason == "insufficient_periods" and result.report is None


def test_a_file_that_starts_on_the_first_still_compares():
    result = _run(_rows("2024-01-01", "2024-02-29"))
    assert result.verdict is Verdict.PASS
    assert result.evidence.tree["windows"]["previous"]["n"]["value"] == 31


def test_monthly_rows_cannot_cover_a_month_partly():
    result = _run(_rows("2024-01-01", "2024-04-01", freq="MS"))
    assert result.verdict is not Verdict.REFUSE


def test_year_to_date_needs_the_whole_prior_span():
    assert _run(_rows("2023-03-10", "2024-06-30"), window="ytd").verdict is Verdict.REFUSE
    assert _run(_rows("2023-01-01", "2024-06-30"), window="ytd").verdict is Verdict.PASS


@pytest.mark.parametrize("start", ["2024-01-20", "2024-01-02"])
def test_the_all_window_splits_the_span_whatever_its_start(start):
    assert _run(_rows(start, "2024-06-30"), window="all").verdict is Verdict.PASS
