"""The segment headline names the group that matters, and "A and who/what B" is two questions."""
import pandas as pd
import pytest

import avaloka.recipes.library as lib
from avaloka.outcomes.semantics import ColumnSemantics
from avaloka.recipes import Intent
from avaloka.recipes.intent import heuristic_intent
from avaloka.recipes.run import load_and_run

INTENT = Intent("which location has the highest salary", "segment",
                {"measure": "salary", "dimension": "location"}, 1.0, "fixture")


def _headline(tmp_path, locations, salaries):
    p = tmp_path / "s.csv"
    pd.DataFrame({"location": locations, "salary": salaries}).to_csv(p, index=False)
    result = load_and_run(lib.SEGMENT, INTENT, p)
    return result.report["headline"]["text"]


def test_the_headline_names_the_top_group(tmp_path):
    assert _headline(tmp_path, ["Austin", "New York", "Austin", "Boston"], [50, 70, 60, 40]).startswith(
        "Austin is the largest group, with ")


@pytest.mark.parametrize("locations, salaries", [
    (["Store 12", "Store 7", "Store 3"], [90, 50, 40]),        # a number may not enter a text slot
    (["{f9}", "b", "c"], [90, 50, 40]),                         # nor may a placeholder
    (["Austin", "Boston", "Denver"], [90, 90, 40]),             # a tie has no top group
])
def test_a_name_that_cannot_be_written_safely_is_left_out(tmp_path, locations, salaries):
    assert _headline(tmp_path, locations, salaries).startswith("The largest group holds ")


SEM = {"order_date": ColumnSemantics(name="order_date", role="time"),
       "revenue": ColumnSemantics(name="revenue", role="measure"),
       "cost": ColumnSemantics(name="cost", role="measure"),
       "customer": ColumnSemantics(name="customer", role="dimension")}


@pytest.mark.parametrize("question", [
    "What is the revenue trend and who are my best customers and predict next year?",
    "how does revenue trend and which customer is the biggest",
])
def test_and_followed_by_a_second_request_is_two_questions(question):
    assert "multi_question" in heuristic_intent(question, SEM, {}).flags


@pytest.mark.parametrize("question", ["Which columns correlate with revenue and cost?",
                                      "How do revenue and cost move over time?"])
def test_and_between_two_things_is_one_question(question):
    assert "multi_question" not in heuristic_intent(question, SEM, {}).flags
