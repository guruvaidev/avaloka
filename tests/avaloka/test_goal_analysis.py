"""Different CLI goals must produce different measured answers, not new titles."""

import json

import pandas as pd
import pytest
from typer.testing import CliRunner

from avaloka.cli import app
from avaloka.goal_analysis import analyze_goal
from avaloka.mission.budget import Budget
from avaloka.mission.context import MissionContext, MissionKind
from avaloka.missions import run_analyze


def _dataset(tmp_path):
    source = tmp_path / "sales.csv"
    pd.DataFrame({
        "Date": ["2026-01-01", "2026-01-02", "2026-02-01", "2026-02-02"],
        "region": ["East", "East", "West", "West"],
        "revenue": [10.0, 20.0, 30.0, 40.0],
        "cost": [5.0, 10.0, 15.0, 20.0],
        "Age": [25.0, None, 35.0, None],
    }).to_csv(source, index=False)
    return source


def _run(tmp_path, source, goal, name):
    out = tmp_path / name
    ctx = MissionContext(
        kind=MissionKind.ANALYZE,
        goal=goal,
        data_source=str(source),
        output_dir=out,
        budget=Budget(),
    )
    run_analyze(ctx)
    return out, json.loads((out / "goal_analysis.json").read_text())


def test_two_goals_on_same_csv_change_the_report_findings(tmp_path):
    source = _dataset(tmp_path)
    missing_out, missing = _run(tmp_path, source, "Analyze missing values in Age", "missing")
    group_out, group = _run(tmp_path, source, "Compare total revenue by region", "groups")

    assert missing["kind"] == "missingness"
    assert missing["metrics"]["Age"]["missing"] == 2
    assert group["kind"] == "group_comparison"
    assert group["metrics"]["groups"] == [
        {"group": "West", "value": 70.0},
        {"group": "East", "value": 30.0},
    ]
    assert missing["findings"] != group["findings"]
    missing_html = (missing_out / "executive_report.html").read_text()
    group_html = (group_out / "executive_report.html").read_text()
    assert "Age: 2 missing" in missing_html
    assert "region=West: sum revenue=70" in group_html
    assert "region=West: sum revenue=70" not in missing_html
    assert "Age: 2 missing" not in group_html
    assert "Goal-specific analysis" in (group_out / "technical_report.html").read_text()
    assert "avaloka analyze" in (group_out / "README.md").read_text()


def test_correlation_and_time_trend_are_measured(tmp_path):
    source = _dataset(tmp_path)
    _, corr = _run(tmp_path, source, "Correlation between revenue and cost", "corr")
    _, trend = _run(tmp_path, source, "Monthly trend in revenue", "trend")
    assert corr["kind"] == "correlation"
    assert {"left": "revenue", "right": "cost", "r": 1.0} in corr["metrics"]["pairs"]
    assert trend["kind"] == "trend"
    assert trend["metrics"]["monthly_values"] == {"2026-01": 30.0, "2026-02": 70.0}


def test_causal_why_question_reports_measured_trend_but_not_a_causal_answer(tmp_path):
    source = _dataset(tmp_path)
    _, result = _run(tmp_path, source, "Why did revenue drop over time?", "why")
    assert result["kind"] == "trend"
    assert result["status"] == "limited"
    assert "not an explanation of its cause" in result["findings"][-1]


def test_unsupported_goal_is_disclosed_instead_of_pretending_to_answer():
    frame = pd.DataFrame({"x": [1, 2], "y": [3, 4]})
    result = analyze_goal(frame, "What caused the CEO to resign?", {"columns": []})
    assert result["status"] == "limited"
    assert "not an answer" in result["findings"][0]


def test_highest_numeric_value_answers_the_requested_statistic_only():
    frame = pd.DataFrame({"salary": [50_000, 70_000, 95_000, 95_000, 120_000, 8_000]})
    result = analyze_goal(frame, "what is the highest salary?", {"columns": []})

    assert result["kind"] == "column_summary"
    assert result["metrics"]["salary"] == {"non_null": 6, "max": 120_000.0}
    assert result["findings"] == ["salary: highest=120,000 (from 6 non-null rows)."]
    assert "mean" not in result["metrics"]["salary"]
    assert "median" not in result["metrics"]["salary"]


def test_numeric_statistic_intents_are_general_across_columns():
    frame = pd.DataFrame({
        "temperature": [10.0, 15.0, 20.0, None],
        "revenue": [100.0, 200.0, 300.0, 400.0],
        "score": [2.0, 6.0, 10.0, 14.0],
    })
    cases = [
        ("What is the lowest temperature?", "temperature", {"min": 10.0}),
        ("What is the total revenue?", "revenue", {"sum": 1000.0}),
        ("What is the average score?", "score", {"mean": 8.0}),
        ("What is the range of score?", "score", {"range": 12.0, "min": 2.0, "max": 14.0}),
        ("How many temperature values are non-null?", "temperature", {}),
    ]

    for goal, column, expected in cases:
        metrics = analyze_goal(frame, goal, {"columns": []})["metrics"][column]
        assert {key: metrics[key] for key in expected} == expected
        if "mean" not in expected:
            assert "mean" not in metrics
        if "median" not in expected:
            assert "median" not in metrics


def test_cli_goal_reaches_the_measured_report(tmp_path):
    source = _dataset(tmp_path)
    output = tmp_path / "cli"
    invocation = CliRunner().invoke(app, [
        "analyze", str(source), "--goal", "Analyze missing values in Age",
        "--output", str(output), "--quiet",
    ])
    assert invocation.exit_code == 0, invocation.output
    report = json.loads((output / "goal_analysis.json").read_text())
    assert report["metrics"]["Age"]["missing"] == 2
    assert "Age: 2 missing" in invocation.output


def test_cli_default_output_preserves_two_runs(tmp_path, monkeypatch):
    source = _dataset(tmp_path)
    monkeypatch.chdir(tmp_path)
    runner = CliRunner()
    for goal in ("Analyze missing values in Age", "Compare total revenue by region"):
        invocation = runner.invoke(app, ["analyze", str(source), "--goal", goal, "--quiet"])
        assert invocation.exit_code == 0, invocation.output
    outputs = sorted((tmp_path / "avaloka-analysis").iterdir())
    assert len(outputs) == 2
    kinds = {
        json.loads((out / "goal_analysis.json").read_text())["kind"]
        for out in outputs
    }
    assert kinds == {"missingness", "group_comparison"}


def _two_revenues():
    return pd.DataFrame({
        "Date": ["2026-01-01", "2026-01-15", "2026-02-01", "2026-02-15"],
        "region": ["East", "West", "East", "West"],
        "gross_revenue": [200.0, 200.0, 200.0, 200.0],
        "net_revenue": [100.0, 100.0, 100.0, 100.0],
        "customer_id": [1, 2, 3, 4],
    })


def test_a_measure_no_column_is_named_is_disclosed_not_counted():
    """'revenue' is part of two column names and the whole of neither. Counting
    rows per region and calling that the answer was the defect (#475)."""
    result = analyze_goal(_two_revenues(), "Total revenue by region", {"columns": []})
    assert result["status"] == "limited"
    assert result["metrics"]["value_column"] is None
    assert "groups" not in result["metrics"]
    assert result["metrics"]["unresolved_measure"]["candidates"] == ["gross_revenue", "net_revenue"]
    assert "gross_revenue, net_revenue" in result["findings"][0]
    assert not any("count rows" in f for f in result["findings"])


def test_a_trend_of_an_unnamed_measure_is_disclosed_not_counted():
    profile = {"columns": [{"name": "Date", "role": "datetime"}]}
    result = analyze_goal(_two_revenues(), "Monthly revenue trend", profile)
    assert result["kind"] == "trend"
    assert result["status"] == "limited"
    assert "monthly_values" not in result["metrics"]


def test_naming_the_column_still_answers():
    result = analyze_goal(_two_revenues(), "Total net_revenue by region", {"columns": []})
    assert result["status"] == "answered"
    assert result["metrics"]["value_column"] == "net_revenue"
    assert {g["value"] for g in result["metrics"]["groups"]} == {200.0}


def test_a_count_goal_is_still_answered_with_a_row_count():
    """An identifier column shares a word with the goal; a count is still the answer."""
    for goal in ("How many customers by region", "Count of rows by region"):
        result = analyze_goal(_two_revenues(), goal, {"columns": []})
        assert result["status"] == "answered", goal
        assert result["metrics"]["aggregation"] == "count", goal


def test_a_missing_group_is_labelled_and_every_group_reports_its_size():
    """A NaN category was printed as the group "nan" and ranked like a real one,
    and a one-row group could top the ranking with no sign of how thin it was."""
    frame = pd.DataFrame({
        "category": ["A", "A", "B", None, None, None],
        "earnings": [10.0, 20.0, 100.0, 40.0, 50.0, 60.0],
    })
    result = analyze_goal(frame, "average earnings by category", {"columns": []})
    groups = {g["group"]: g["value"] for g in result["metrics"]["groups"]}
    assert groups == {"B": 100.0, "(missing)": 50.0, "A": 15.0}
    assert "nan" not in groups
    assert result["metrics"]["group_sizes"] == {"B": 1, "(missing)": 3, "A": 2}
    assert "category=B: mean earnings=100 (n=1)." in result["findings"]
    assert any("3 rows have no category value" in f for f in result["findings"])


def test_correlation_reports_rank_correlation_beside_pearson():
    """One extreme row drags Pearson down while the ranks still move together."""
    frame = pd.DataFrame({
        "uploads": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 1_000_000.0],
        "earnings": [10.0, 20.0, 30.0, 40.0, 50.0, 60.0, 5.0],
    })
    result = analyze_goal(frame, "correlation between uploads and earnings", {"columns": []})
    pair = result["metrics"]["pairs"][0]
    rank = result["metrics"]["rank_pairs"][0]
    assert pair["r"] < 0  # Pearson is dominated by the single outlier
    assert rank["rho"] > pair["r"]
    assert "Spearman rho=" in result["findings"][0]


def test_a_null_like_label_that_ranks_is_flagged_not_silently_counted():
    """The loader keeps "nan" in a text column as a label by policy. When it ranks
    among the groups the report must say it may be missing data."""
    frame = pd.DataFrame({
        "category": ["A", "A", "nan", "nan", "nan"],
        "earnings": [10.0, 20.0, 40.0, 50.0, 60.0],
    })
    result = analyze_goal(frame, "average earnings by category", {"columns": []})
    assert any(
        "'nan' (3 rows) is a null-like word" in f and "exclude it" in f
        for f in result["findings"]
    )
    plain = analyze_goal(frame.assign(category=["A", "A", "B", "B", "B"]),
                         "average earnings by category", {"columns": []})
    assert not any("null-like" in f for f in plain["findings"])


def test_a_rank_only_relationship_is_reported_even_among_many_pairs():
    """Spearman was computed only for the five strongest Pearson pairs, so a
    relationship that one extreme row hides from Pearson fell outside them as
    soon as there were more than five pairs."""
    import numpy as np
    rng = np.random.default_rng(7)
    n = 60
    base = rng.normal(size=n)
    frame = pd.DataFrame({f"c{i}": base + rng.normal(scale=0.3 + 0.1 * i, size=n) for i in range(4)})
    uploads = np.arange(1.0, n + 1)
    earnings = uploads * 10.0
    uploads[-1] = 1e9  # one channel drags Pearson toward zero
    earnings[-1] = 0.0
    frame["uploads"] = uploads
    frame["earnings"] = earnings
    result = analyze_goal(frame, "what is the relationship in this data", {"columns": []})
    pearson_top = {(p["left"], p["right"]) for p in result["metrics"]["pairs"]}
    assert ("uploads", "earnings") not in pearson_top  # the old selection missed it
    reported = {(p["left"], p["right"]): p for p in result["metrics"]["rank_pairs"]}
    assert ("uploads", "earnings") in reported
    assert reported[("uploads", "earnings")]["rho"] > 0.9
    assert any(f.startswith("uploads and earnings:") and "Spearman rho=" in f for f in result["findings"])


def test_a_real_missing_category_is_not_merged_with_absent_values():
    """A category literally named "(missing)" must stay apart from rows with no value."""
    frame = pd.DataFrame({
        "category": ["(missing)", "(missing)", None, "A"],
        "earnings": [10.0, 20.0, 90.0, 5.0],
    })
    result = analyze_goal(frame, "average earnings by category", {"columns": []})
    sizes = result["metrics"]["group_sizes"]
    assert sizes["(missing)"] == 2
    assert sizes["(missing: no value)"] == 1
    assert any("1 rows have no category value" in f and "(missing: no value)" in f
               for f in result["findings"])


def _diamonds_frame():
    return pd.DataFrame({
        "carat": [0.5, 1.0, 1.5, 2.0],
        "price": [1000.0, 5000.0, 9000.0, 16000.0],
        "cut": ["Good", "Good", "Ideal", "Ideal"],
        "clarity": ["IF", "SI1", "IF", "SI1"],
    })


def test_two_group_columns_are_disclosed_not_silently_dropped():
    result = analyze_goal(_diamonds_frame(), "average price by cut and clarity", {})
    assert result["status"] == "limited"
    assert "groups" not in result["metrics"]
    assert "cut" in result["findings"][0] and "clarity" in result["findings"][0]


def test_ratio_goal_is_disclosed_not_answered_with_one_column():
    result = analyze_goal(_diamonds_frame(), "average price per carat by cut", {})
    assert result["status"] == "limited"
    assert "ratio" in result["findings"][0]


def test_single_group_column_still_answered():
    result = analyze_goal(_diamonds_frame(), "average price by cut", {})
    assert result["status"] == "answered"
    assert result["metrics"]["group_column"] == "cut"


@pytest.mark.parametrize("goal", [
    "average price by cut, clarity",
    "average price by cut & clarity",
    "average price by cut and store_type",
])
def test_every_way_of_naming_two_groups_is_disclosed(goal):
    frame = _diamonds_frame().assign(store_type=[1, 2, 1, 2])
    result = analyze_goal(frame, goal, {})
    assert result["status"] == "limited"
    assert "groups" not in result["metrics"]


@pytest.mark.parametrize("goal", [
    "average price by cut where clarity is IF",
    "average price by cut for clarity IF",
    "average price by cut in clarity IF",
    "average price by cut, excluding clarity SI1",
])
def test_a_column_named_in_a_filter_is_not_a_second_group(goal):
    result = analyze_goal(_diamonds_frame(), goal, {})
    assert result["status"] == "answered"
    assert result["metrics"]["group_column"] == "cut"

