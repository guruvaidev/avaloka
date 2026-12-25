"""A summed measure on a sampled run is scaled up to the file, and the report says so.

Before this, the monthly SUM of the sample's rows was read as if it were the
file's monthly total: a trend that really went from 1,528 to 3,424 read
"moved from 289 to 577", a firm figure about a third to a sixth of the truth.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

import avaloka.recipes.library as lib
from avaloka.recipes import Intent, Verdict
from avaloka.recipes.budget import Budget
from avaloka.recipes.run import load_and_run

BUDGET = Budget(max_rows=2000, sample_rows=2000)   # a 12,000-row file is sampled to 2,000 rows


@pytest.fixture()
def csv(tmp_path):
    rng = np.random.default_rng(11)
    n = 12_000
    days = pd.date_range("2024-01-01", "2024-12-31", periods=n).normalize()
    df = pd.DataFrame({"date": days.strftime("%Y-%m-%d"),
                       "region": rng.choice(["north", "south", "east"], n, p=[0.5, 0.3, 0.2]),
                       "revenue": np.round(rng.uniform(5, 15, n) * (1 + days.month / 6), 2)})
    p = tmp_path / "big.csv"
    df.to_csv(p, index=False)
    return p, df


def _monthly(df):
    return df.groupby(df["date"].str[:7])["revenue"].sum()


def test_a_sampled_trend_reports_totals_of_the_file_not_of_the_sample(csv):
    path, df = csv
    result = load_and_run(lib.TREND, Intent("q", "trend", {"measure": "revenue", "time": "date", "grain": "month"}, 1.0, "fixture"),
                          path, budget=BUDGET)
    assert result.verdict is Verdict.QUALIFIED
    full = _monthly(df)
    ev = result.evidence.tree["periods"]
    assert ev["first"]["value"] == pytest.approx(full.iloc[0], rel=0.25)
    assert ev["last"]["value"] == pytest.approx(full.iloc[-1], rel=0.25)
    assert ev["peak"]["value"] > full.max() * 0.7        # not a sixth of it
    text = " ".join(c["text"] for c in result.report["caveats"])
    assert "scaled up from the sample" in text and "estimates" in text


def test_a_whole_file_is_not_scaled_and_says_nothing_about_it(csv):
    path, df = csv
    result = load_and_run(lib.TREND, Intent("q", "trend", {"measure": "revenue", "time": "date", "grain": "month"}, 1.0, "fixture"),
                          path, budget=Budget())          # the default budget reads 12,000 rows whole
    assert "scaled" not in str(result.report["caveats"])
    assert result.evidence.tree["periods"]["first"]["value"] == pytest.approx(_monthly(df.drop_duplicates()).iloc[0], rel=1e-6)  # the recipes count distinct rows


def test_sampled_segment_totals_are_the_files(csv):
    path, df = csv
    result = load_and_run(lib.SEGMENT, Intent("q", "segment", {"measure": "revenue", "dimension": "region"}, 1.0, "fixture"),
                          path, budget=BUDGET)
    full = df.groupby("region")["revenue"].sum()
    assert result.evidence.tree["groups"]["total"]["value"] == pytest.approx(full.sum(), rel=0.1)
    assert result.evidence.tree["groups"]["largest_total"]["value"] == pytest.approx(full.max(), rel=0.15)
    assert "scaled up" in str(result.report["caveats"])


def test_a_sampled_comparison_reports_window_totals_of_the_file(csv):
    path, df = csv
    result = load_and_run(lib.COMPARE_PERIODS, Intent("q", "compare_periods",
                          {"measure": "revenue", "time": "date", "window": "last_period"}, 1.0, "fixture"), path, budget=BUDGET)
    full = _monthly(df)
    cur = result.evidence.tree["windows"]["current"]["value"]["value"]
    assert cur == pytest.approx(full.iloc[-1], rel=0.25)


def test_a_rate_is_averaged_not_scaled(tmp_path, csv):
    _, df = csv
    p = tmp_path / "rate.csv"
    df.assign(conversion_rate=0.2).drop(columns="revenue").to_csv(p, index=False)
    result = load_and_run(lib.TREND, Intent("q", "trend", {"measure": "conversion_rate", "time": "date", "grain": "month"}, 1.0, "fixture"),
                          p, budget=BUDGET)
    assert result.evidence.tree["periods"]["first"]["value"] == pytest.approx(0.2, abs=0.01)


def test_a_sampled_sum_trend_reports_no_spread_of_moves(csv):
    """The spread of period-to-period moves of per-month sample sums mostly measured sampling noise
    (10x the file's own); it is dropped on a sampled sum, kept everywhere else."""
    path, df = csv
    intent = Intent("q", "trend", {"measure": "revenue", "time": "date", "grain": "month"}, 1.0, "fixture")
    sampled = load_and_run(lib.TREND, intent, path, budget=BUDGET)
    ids = {k["id"] for k in sampled.report["kpis"]}
    assert "volatility" not in ids
    text = str(sampled.report)
    assert "typical size" not in text
    assert "each period's total is estimated from a sample" in text
    whole = load_and_run(lib.TREND, intent, path, budget=Budget())
    assert "volatility" in {k["id"] for k in whole.report["kpis"]}
    assert "typical size" in str(whole.report)
    # what the dropped figure would have said, against the file's own: noise, not signal
    rows = sampled.report["method"]["sample"]
    assert rows["is_sampled"] and rows["rows_analyzed"] < rows["total_rows"]


def test_a_recipe_with_no_totals_is_not_told_it_was_scaled(csv):
    path, _ = csv
    result = load_and_run(lib.DESCRIBE, Intent("q", "describe", {"measure": "revenue"}, 1.0, "fixture"), path, budget=BUDGET)
    assert result.report["method"]["sample"]["is_sampled"] and "scaled" not in str(result.report["caveats"])


@pytest.mark.parametrize("recipe, params, question", [
    ("trend", {"measure": "revenue", "time": "date", "grain": "month"}, "what is the average revenue by month?"),
    ("compare_periods", {"measure": "revenue", "time": "date", "window": "last_period"}, "what is the mean revenue this month vs last?"),
])
def test_an_average_question_gets_a_mean_not_a_total(csv, recipe, params, question):
    path, df = csv
    lib_recipe = lib.TREND if recipe == "trend" else lib.COMPARE_PERIODS
    mean = load_and_run(lib_recipe, Intent(question, recipe, params, 1.0, "fixture"), path, budget=Budget())
    total = load_and_run(lib_recipe, Intent("revenue by month", recipe, params, 1.0, "fixture"), path, budget=Budget())
    assert mean.verdict in (Verdict.PASS, Verdict.QUALIFIED), (mean.verdict, mean.reason)
    key = ("periods", "last") if recipe == "trend" else ("windows", "current")
    m, t = mean.evidence.tree, total.evidence.tree
    mv = (m[key[0]][key[1]] if recipe == "trend" else m[key[0]][key[1]]["value"])["value"]
    tv = (t[key[0]][key[1]] if recipe == "trend" else t[key[0]][key[1]]["value"])["value"]
    last_month = df.drop_duplicates()[df.drop_duplicates()["date"].str[:7] == "2024-12"]["revenue"]
    assert mv == pytest.approx(last_month.mean(), rel=1e-6) and tv == pytest.approx(last_month.sum(), rel=1e-6)
    assert "Mean of" in str(mean.report["method"]) or "mean" in str(mean.report["method"]).lower()
