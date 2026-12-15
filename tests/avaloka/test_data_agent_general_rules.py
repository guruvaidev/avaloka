"""The question rules follow what the question asks for, in general English."""
import re
from pathlib import Path

import pytest

import avaloka.data_agent as package
from avaloka.data_agent.mission import SYSTEM_PROMPT
from avaloka.data_agent.specialists import build_question_plan


@pytest.mark.parametrize("question", [
    "How much rain fell at the weather station in May?",
    "What is the highest average temperature recorded?",
    "What's our total ticket income for the spring fair?",
    "What percentage of seats were empty?",
    "Show me the number of overdue library loans.",
    "Compute the median wait at the clinic desk.",
    "Average dwell time by platform?",
    "Which gate was busiest, and the total passengers through it?",
])
def test_an_explicit_ask_for_a_quantity_requires_a_number(question):
    assert build_question_plan(question).numeric_result_required


@pytest.mark.parametrize("question", [
    "Which orchard row has the highest average yield?",
    "Tell me the row with the highest average yield.",
    "Find the baker with the lowest total waste.",
    "Name the swimmer whose lap average improved most.",
    "Give back whichever causes apply, given the error count.",
    "Is the booking's status label right?",
])
def test_a_quantity_word_that_only_picks_the_answer_does_not(question):
    assert not build_question_plan(question).numeric_result_required


def test_compute_is_a_request_like_any_other():
    assert build_question_plan("Calculate the average queue length.").numeric_result_required


@pytest.mark.parametrize("question,shape", [
    ("Which volunteers missed a shift?", "list"),
    ("Which class has the most pupils?", "scalar"),
    ("Which has the longest queue?", "scalar"),
    ("Show each stall and its takings.", "table"),
])
def test_output_shape_comes_from_the_grammar(question, shape):
    assert build_question_plan(question).output_shape == shape


@pytest.mark.parametrize("question", [
    "Reply with only the stall name.", "Answer just the stall name.", "Return only the stall name.",
])
def test_a_request_for_a_bare_answer_is_recognised(question):
    assert build_question_plan(question).return_only


def test_the_package_names_no_benchmark():
    for path in Path(package.__file__).parent.glob("*.py"):
        found = re.findall(r"DataAgentBench|\bDAB\b|\brc\d+\b", path.read_text(encoding="utf-8"))
        assert not found, f"{path.name}: {found}"


def test_the_prompt_leaves_the_categories_to_the_question():
    assert "primary subject" not in SYSTEM_PROMPT
