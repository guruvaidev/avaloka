"""The review gate accepts a digit-free answer to a numeric question only when it is
a refusal that checks out against the schema; every other digit-free answer fails."""

import pytest

from avaloka.data_agent import (DataMissionRequest, DataQueryMission, ModelResponse,
                                ModelToolCall, ModelUsage, SourceSchema, TableSchema,
                                ToolObservation, build_question_plan, grounded_refusal,
                                review_answer)

QUESTION = "What is the mean of the column revenue?"
SCHEMA = SourceSchema({
    "sales": TableSchema(("Order ID", "units", "unit_price", "region"), rows=40,
                         distinct={"region": 4}),
    "tiny": TableSchema(("g", "v"), rows=3, distinct={"g": 1}),
})


def review(answer, schema=SCHEMA, question=QUESTION):
    return review_answer(build_question_plan(question), answer,
                         evidence_refs=["q1"], successful_evidence=1, schema=schema)


# ---- grounded refusals pass
@pytest.mark.parametrize("answer", [
    "There is no revenue column in this table.",
    "There is no 'revenue' column in the sales table; the columns are units and unit_price.",
    "The column revenue does not exist in the data.",
    "The data does not have a Revenue column.",
    "There is no revenues column, so the mean cannot be computed.",
    "I could not compute it: the data has no margin column.",
    "There is no orders table in this source.",
])
def test_absent_column_or_table_is_a_grounded_refusal(answer):
    question = "How many orders are there?" if "orders table" in answer else QUESTION
    plan = build_question_plan(question)
    assert plan.numeric_result_required
    verdict = review(answer, question=question)
    assert verdict.status == "pass", verdict.findings


def test_too_few_rows_is_grounded_when_the_count_is_true():
    assert review("Only 3 rows are in the tiny table, too few to test.").status == "pass"
    assert review("There are only three rows in tiny, so no p-value.").status == "pass"
    assert review("Fewer than 5 rows are present, so I cannot report a p-value.").status == "pass"
    assert review("The group column has only one group, so no comparison is possible.").status == "pass"


def test_too_few_rows_claim_that_is_false_fails():
    assert review("There are only two rows, which is too few.").status == "repair"
    assert review("Fewer than one row is present.").status == "repair"
    assert review("There are only two groups here.").status == "repair"
    # an unstated count cannot be checked
    assert review("There are too few rows.").status == "repair"


# ---- everything else without a digit still fails
@pytest.mark.parametrize("answer", [
    "banana",
    "The weather is fine today.",
    "I cannot say.",
])
def test_ungrounded_digit_free_answers_fail(answer):
    assert review(answer).status == "repair"


def test_refusal_naming_a_column_that_exists_fails():
    for answer in ("There is no units column in this table.",
                   "There is no order id column.",          # spaces vs the real "Order ID"
                   "The column unit_prices does not exist.",  # plural of an existing one
                   "There is no region column."):
        assert review(answer).status == "repair", answer


def test_a_name_merely_related_to_an_existing_column_is_not_decided():
    # "price" is not "unit_price": not matched into existence, but not called absent either
    assert grounded_refusal("There is no price column.", SCHEMA) is None
    assert review("There is no price column.").status == "repair"


def test_without_a_schema_a_refusal_is_not_grounded():
    assert review("There is no revenue column in this table.", schema=None).status == "repair"
    assert grounded_refusal("There is no revenue column.", SourceSchema({})) is None


def test_one_true_claim_does_not_launder_a_false_one():
    assert review("There is no revenue column and no units column.").status == "repair"


def test_numeric_answers_pass_as_before():
    assert review("The mean is 12.5").status == "pass"
    assert review("12.5", schema=None).status == "pass"
    # a grounded refusal that ALSO names a number is unaffected
    assert review("There is no revenue column; the table has 40 rows.").status == "pass"


def test_other_rules_still_apply_to_a_grounded_refusal():
    plan = build_question_plan("What is the mean of the column revenue? Return only the number.")
    verdict = review_answer(plan, "There is no revenue column.\n\nHere is the answer: none",
                            evidence_refs=["q1"], successful_evidence=1, schema=SCHEMA)
    assert verdict.status == "repair"
    assert review_answer(plan, "There is no revenue column.", evidence_refs=[],
                         successful_evidence=1, schema=SCHEMA).status == "repair"


# ---- through the mission
class _Provider:
    def __init__(self, answer):
        self.responses = [
            ModelResponse("r1", None, [ModelToolCall("q1", "list_tables", {})], ModelUsage()),
            ModelResponse("r2", None, [ModelToolCall("a1", "return_answer",
                                                     {"answer": answer, "evidence_refs": ["q1"]})], ModelUsage()),
            ModelResponse("r3", None, [ModelToolCall("a2", "return_answer",
                                                     {"answer": answer, "evidence_refs": ["q1"]})], ModelUsage()),
        ]

    def complete(self, messages, tools, *, timeout_s):
        return self.responses.pop(0)


class _Tools:
    def specs(self):
        return [{"type": "function", "function": {"name": "list_tables", "parameters": {"type": "object"}}}]

    def execute(self, name, arguments, *, call_id):
        return ToolObservation(True, '{"sales": ["units"]}', result_key="r", rows_read=1, bytes_read=20)

    def close(self):
        return None


def _run(answer, schema):
    return DataQueryMission(_Provider(answer), _Tools()).run(DataMissionRequest(
        task_id="t", question=QUESTION, database_description="table: sales", model="fake",
        schema=schema))


def test_mission_ends_answered_on_a_grounded_refusal():
    result = _run("There is no revenue column in this table.", SCHEMA)
    assert result.termination_reason == "return_answer"
    assert result.answer == "There is no revenue column in this table."
    assert result.review_status == "pass"


def test_mission_still_ends_review_failed_on_an_ungrounded_answer():
    for answer, schema in (("banana", SCHEMA),
                           ("There is no units column.", SCHEMA),
                           ("There is no revenue column in this table.", None)):
        result = _run(answer, schema)
        assert result.termination_reason == "review_failed", answer
        assert result.answer is None
