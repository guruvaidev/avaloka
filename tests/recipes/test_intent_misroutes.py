"""Routing rules that must hold for any wording and any column names.

Three misroutes the golden set exposed, each pinned here on questions and
tables the golden set does not contain, so a rule that merely memorised a
golden question would fail. Negatives keep the neighbouring routes in place.
"""

from __future__ import annotations

import pytest

from avaloka.outcomes.semantics import ColumnSemantics
from avaloka.recipes.intent import heuristic_intent

HR = {"hire_date": "time", "department": "dimension", "salary": "measure", "tenure": "measure",
      "employee_id": "id"}
SAAS = {"signup_date": "time", "plan": "dimension", "country": "dimension", "mrr": "measure",
        "seats": "measure", "account_id": "id"}
OPS = {"ts": "time", "service": "dimension", "latency_ms": "measure", "errors": "measure",
       "request_id": "id"}
CHURN = {"month": "time", "product": "dimension", "price": "measure", "churn": "measure",
         "customer_id": "id"}


def route(question: str, columns: dict[str, str]):
    sem = {n: ColumnSemantics(name=n, role=r) for n, r in columns.items()}
    return heuristic_intent(question, sem, {})


@pytest.mark.parametrize("question,columns", [
    ("Compare the distribution of salary", HR),
    ("Let's compare the variability of tenure", HR),
    ("Compare the range of latency_ms", OPS),
    ("compare the variation in mrr", SAAS),
])
def test_comparing_a_distribution_is_describe(question, columns):
    assert route(question, columns).recipe == "describe"


@pytest.mark.parametrize("question,columns,recipe", [
    ("Compare salary to last quarter", HR, "compare_periods"),
    ("Compare this year versus last year", SAAS, "compare_periods"),
    ("Compare the spread of salary versus last year", HR, "compare_periods"),
    ("Compare mrr by plan", SAAS, "segment"),
])
def test_comparing_periods_or_groups_is_unchanged(question, columns, recipe):
    assert route(question, columns).recipe == recipe


@pytest.mark.parametrize("question,columns", [
    ("Average salary by department", HR),
    ("Mean latency_ms per service", OPS),
    ("What is the median mrr by country?", SAAS),
    ("Average errors or latency_ms by service", OPS),
])
def test_a_statistic_by_a_dimension_is_segment(question, columns):
    assert route(question, columns).recipe == "segment"


@pytest.mark.parametrize("question,columns,recipe", [
    ("What is the average salary?", HR, "describe"),
    ("Show me the spread of mrr by plan", SAAS, "describe"),
    ("Distribution of latency_ms by service", OPS, "describe"),
    ("Salary trend by month", {**HR, "month": "time"}, "trend"),
])
def test_no_grouping_or_a_shape_word_keeps_describe_or_trend(question, columns, recipe):
    assert route(question, columns).recipe == recipe


@pytest.mark.parametrize("question,columns", [
    ("Which department has the highest salary?", HR),
    ("Which plan generates the most mrr?", SAAS),
    ("Which service drives the largest latency_ms", OPS),
    ("Which country brings in the best mrr", SAAS),
])
def test_ranking_the_groups_is_segment(question, columns):
    assert route(question, columns).recipe == "segment"


def test_a_ranking_with_a_causal_verb_is_segment_but_still_flagged_causal():
    intent = route("Which plan drives the most mrr?", SAAS)
    assert intent.recipe == "segment"
    assert "causal_question" in intent.flags
    assert "ambiguous" not in intent.flags


@pytest.mark.parametrize("question,columns", [
    ("Does price drive churn?", CHURN),
    ("What drives salary?", HR),
    ("Which factors drive churn the most?", CHURN),
    ("Which product features drive churn the most?", CHURN),
    ("Why did latency_ms go up, what causes it?", OPS),
])
def test_genuine_causal_questions_stay_drivers_and_flagged(question, columns):
    intent = route(question, columns)
    assert intent.recipe == "regress"
    assert "causal_question" in intent.flags
