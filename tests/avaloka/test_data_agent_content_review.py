"""A reply with no tool call is not final until it is reviewed: a data-style reply is held to
the tool-answer review and to the rule that its figures were read from a tool result; plain
chat passes untouched, with no extra model call."""

from __future__ import annotations

import copy

import pytest

from avaloka.data_agent import (DataMissionRequest, DataQueryMission, MissionPolicy, ModelResponse,
                                ModelToolCall, ModelUsage, SourceSchema, TableSchema,
                                ToolObservation, is_data_style)
from avaloka.data_agent.content_review import figures, known_values, supported, unsupported_figures

QUESTION = "What is the average order value in the orders table?"
RESULT = '{"avg_order_value": 41.6667, "n": 28, "total": 1,250.50, "share": 0.452}'


class Script:
    """Replies in order: ("tool",) runs query_db, a string is a plain content reply,
    ("answer", text) is return_answer."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = []

    def complete(self, messages, tools, *, timeout_s):
        self.calls.append(copy.deepcopy(messages))
        step = self.steps.pop(0)
        if step == ("tool",):
            return ModelResponse("r", None, [ModelToolCall("q1", "query_db", {})], ModelUsage())
        if isinstance(step, tuple):
            return ModelResponse("r", None, [ModelToolCall("a1", "return_answer", {"answer": step[1]})], ModelUsage())
        return ModelResponse("r", step, [], ModelUsage())


class Tools:
    def specs(self):
        return []

    def execute(self, name, arguments, *, call_id):
        return ToolObservation(True, RESULT, result_key="k", rows_read=28, bytes_read=1)

    def close(self):
        pass


SCHEMA = SourceSchema({"orders": TableSchema(("id", "amount", "region"), rows=28, distinct={"region": 4})})


def run(steps, *, review=True, question=QUESTION, schema=SCHEMA, description="an orders table"):
    provider = Script(steps)
    policy = MissionPolicy(enable_specialists=False, review_content_answers=review)
    result = DataQueryMission(provider, Tools()).run(DataMissionRequest(
        task_id="t", question=question, database_description=description, model="m",
        policy=policy, schema=schema))
    return result, provider


# ------------------------------------------------------------------ the failing case
UNSUPPORTED = "The average order value is 52.17."


def test_before_the_flag_an_unsupported_number_ends_the_mission_unreviewed():
    result, _ = run([("tool",), UNSUPPORTED], review=False)
    assert result.termination_reason == "content_answer" and result.answer == UNSUPPORTED
    assert result.review_status is None                       # review never ran


def test_an_unsupported_number_fails_review_and_is_repaired_once():
    result, provider = run([("tool",), UNSUPPORTED, "The average order value is 41.67."])
    assert result.review_repairs == 1
    assert "52.17 not in any tool result" in str(provider.calls[-1][-1]["content"])
    assert result.termination_reason == "content_answer" and result.answer == "The average order value is 41.67."
    assert result.review_status == "pass" and result.verification_statement is None


def test_still_unsupported_after_the_repair_is_could_not_verify_never_a_pass():
    result, _ = run([("tool",), UNSUPPORTED, "Honestly it is 52.17."])
    assert result.termination_reason == "review_failed" and result.answer is None
    assert result.error_kind == "answer_error" and result.review_repairs == 1
    assert result.review_status == "repair"
    assert result.verification_statement.startswith("Could not verify this answer against the data")
    assert "52.17" in result.verification_statement


def test_the_repair_can_call_a_tool_and_answer_through_return_answer():
    result, _ = run([("tool",), UNSUPPORTED, ("tool",), ("answer", "41.67")])
    assert result.termination_reason == "return_answer" and result.answer == "41.67"


# ------------------------------------------------------------------ the passing cases
def test_the_same_answer_with_the_number_in_tool_evidence_passes():
    result, _ = run([("tool",), "The average order value is 41.67."])
    assert result.termination_reason == "content_answer" and result.review_repairs == 0
    assert result.review_status == "pass" and result.answer == "The average order value is 41.67."


@pytest.mark.parametrize("reply", [
    "The average order value is 41.6667.",                    # exact
    "The average order value is about 42.",                   # rounded to the integer
    "Average order value: $41.7 across 28 orders.",           # rounded, a count from the result
    "Total revenue was 1250.5.",                              # thousands separator dropped
    "The total is 1,250.50.",
    "That is 45.2% of orders.",                               # a fraction written as a percentage
    "The total is about 1.3 thousand.",                       # scaled
])
def test_formatting_and_rounding_of_a_tool_figure_do_not_block(reply):
    result, _ = run([("tool",), reply])
    assert result.review_status == "pass" and result.answer == reply, result.verification_statement


def test_a_number_copied_from_the_schema_profile_passes():
    result, _ = run([("tool",), "The orders table has 28 rows and 3 columns, in 4 regions."])
    assert result.review_status == "pass" and result.review_repairs == 0


def test_a_number_from_the_question_passes():
    result, _ = run([("tool",), "For the 2024 orders the average is 41.67."], question=QUESTION + " Use 2024.")
    assert result.review_status == "pass"


def test_a_number_that_is_only_close_does_not_pass():
    result, _ = run([("tool",), "The average order value is 41.9.", "It is 41.9."])
    assert result.termination_reason == "review_failed"


# ------------------------------------------------------------------ plain chat
@pytest.mark.parametrize("reply", [
    "Hello! How can I help with your data?",
    "Thanks, glad that helped.",
    "I can query your tables, compute statistics and explain results. What would you like to know?",
    "Do you mean the 2023 orders or the 2024 orders?",        # a clarifying question may name a figure
    "Which column holds the order value?",
])
def test_plain_chat_passes_untouched_with_no_extra_model_call(reply):
    result, provider = run([("tool",), reply])
    assert result.termination_reason == "content_answer" and result.answer == reply
    assert result.review_status is None and result.review_repairs == 0
    assert len(provider.calls) == 2                            # the tool call and the reply: nothing more
    assert not any(e.get("kind") == "review_verdict" for e in result.trajectory)


def test_is_data_style_is_deterministic_and_conservative():
    assert is_data_style("The mean is 3.2.") and is_data_style("| a | 3 |\n| b | 4 |")
    assert is_data_style("| region | n |\n| N | 12 |\nWhich one do you want?")   # a table beats the question mark
    assert not is_data_style("hello") and not is_data_style("") and not is_data_style("Is it the 2024 table?")
    # identifiers, dates, list markers and ordinals are not figures
    assert not is_data_style("Use column `col2` for the 2nd step on 2024-03-05.")
    assert not is_data_style("1. Load the data\n2. Compute the mean")


# ------------------------------------------------------------------ the other rules apply
def test_a_grounded_refusal_passes():
    reply = "I cannot answer: the orders table has no discount column."
    result, _ = run([("tool",), reply])
    assert result.review_status == "pass" and result.answer == reply


def test_a_grounded_row_count_refusal_passes():
    reply = "I cannot compute a trend: the orders table has only 28 rows."
    result, _ = run([("tool",), reply])
    assert result.review_status == "pass"


def test_a_content_reply_that_states_the_quality_caution_passes():
    from avaloka.data_agent import profile_frames
    import numpy as np, pandas as pd
    r = np.random.default_rng(1)
    target = r.normal(10, 2, 200)
    target[:140] = np.nan
    q = profile_frames({"data": pd.DataFrame({"x": r.normal(size=200), "target": target})})
    provider = Script([("tool",), "Caution: 70% of the values in column target are missing (140 of 200); "
                                  "the mean of the 60 present values is 41.67."])
    result = DataQueryMission(provider, Tools()).run(DataMissionRequest(
        task_id="t", question="What is the mean of column target?", database_description="a table",
        model="m", policy=MissionPolicy(enable_specialists=False), quality=q))
    assert result.review_status == "pass" and result.review_repairs == 0 and not result.quality_cautions_appended


def test_a_quality_only_failure_still_gets_the_caution_placed_by_code():
    from avaloka.data_agent import profile_frames
    import numpy as np, pandas as pd
    r = np.random.default_rng(1)
    target = r.normal(10, 2, 200)
    target[:140] = np.nan
    q = profile_frames({"data": pd.DataFrame({"x": r.normal(size=200), "target": target})})
    provider = Script([("tool",), "The mean of target is 41.67.", "The mean of target is 41.67."])
    result = DataQueryMission(provider, Tools()).run(DataMissionRequest(
        task_id="t", question="What is the mean of column target?", database_description="a table",
        model="m", policy=MissionPolicy(enable_specialists=False), quality=q))
    assert result.termination_reason == "content_answer" and result.quality_cautions_appended


# ------------------------------------------------------------------ the matcher
def test_figures_normalise_formatting():
    vals = {round(f.value, 3) for f in figures("1,250.50 and 45% and 2.5 million and 3e2 and 10k")}
    assert vals == {1250.5, 45.0, 2_500_000.0, 300.0, 10_000.0}


def test_supported_respects_the_stated_precision():
    known = known_values("value 41.6667")
    assert supported(figures("41.67")[0], known) and supported(figures("42")[0], known)
    assert not supported(figures("41.68")[0], known) and not supported(figures("43")[0], known)


def test_a_named_threshold_is_a_convention_not_a_result():
    known = known_values("p_value=0.0213")
    assert unsupported_figures("p = 0.0213, below alpha = 0.05; significant at the 95% confidence level.", known) == []
    assert unsupported_figures("The p-value is 0.0313.", known) == ["0.0313"]      # a result is still checked
    assert unsupported_figures("The mean is 0.05.", known) == ["0.05"]            # a bare 0.05 is not a threshold


def test_integer_evidence_is_not_matched_by_a_neighbour():
    assert unsupported_figures("There are 12 orders.", known_values("n=11")) == ["12"]
    assert unsupported_figures("There are 12 orders.", known_values("n=12")) == []
