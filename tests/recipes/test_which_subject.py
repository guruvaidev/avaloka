""""Which <thing> ..." about a thing no column is named for says what it grouped by instead."""
from pathlib import Path

import pandas as pd
import pytest

from avaloka.outcomes import semantics
from avaloka.recipes import Verdict
from avaloka.recipes.ask import answer, unnamed_subject

REPO = Path(__file__).resolve().parents[2]
FOOTBALL = REPO / "app/sample_data/2021-2022 Football Team Stats.csv"
SAID = "No column is named “team”, so this compares groups of “country”."
SEM = semantics.infer(pd.DataFrame({
    "country": ["a", "b", "c"] * 30, "sales_region": ["x", "y", "z"] * 30,
    "product_category": ["p", "q", "r"] * 30, "revenue": range(90)}))


@pytest.mark.parametrize("question", [
    "Which country has the most revenue?",
    "Which countries have the most revenue?",
    "Which region has the most revenue?",
    "Which category sells the most revenue?",
    "Which product category earns the most?",
    "Which group has the most revenue?",
    "Which one is the largest?",
    "Which sells the most?",
    "What is the revenue by country?",
    "Show total revenue by country",
    "Which columns move together?",
])
def test_ordinary_questions_are_left_alone(question):
    assert unnamed_subject(question, {"dimension": "country"}, SEM) is None


def test_naming_the_grouping_column_is_enough():
    assert unnamed_subject("Which team has the most revenue by country?", {"dimension": "country"}, SEM) is None


def test_a_thing_no_column_is_named_for_is_noticed():
    assert unnamed_subject("Which team has the most revenue?", {"dimension": "country"}, SEM) == ("team", "country")


def _ask(question, measure):
    return answer(FOOTBALL, question, clarify={"parameter": "measure", "option": measure})[0]


def test_the_football_report_says_it_grouped_by_country():
    result = _ask("Which team has the most wins?", "W")
    assert result.verdict is Verdict.QUALIFIED, (result.verdict, result.reason)
    assert result.report["headline"]["text"].startswith(SAID)
    assert result.report["caveats"][0]["text"] == SAID


def test_the_football_question_about_a_column_is_unchanged():
    result = _ask("Which country has the most points?", "Pts")
    assert "No column is named" not in str(result.report["headline"]) + str(result.report["caveats"])


def test_the_notice_survives_both_exports():
    from avaloka.outcomes.render_html import render_html
    from avaloka.outcomes.render_md import render_md

    report = _ask("Which team has the most wins?", "W").report
    assert "No column is named" in render_html(report) and "No column is named" in render_md(report)
