"""After Avaloka has answered, she does not ask whether the answer was right.

Owner rule (1.7): the verifier agents verify the answer. The reply states the
answer, states what was verified as a plain statement, and ends with ONE
question about extending the analysis. Offers of code and chart are passive
details, never questions. A real clarifying question stays, but only BEFORE
anything ran (no answer yet), and a failed or uncertain check says so plainly
instead of asking the user to judge.

The data is the 28-row ``insurance_data__1`` the defect report used:
age, affordibility, bought_insurance. The repo carries no copy of it, so the
ages are constructed (27 of the usual sample's values plus 46) to sum to 1117:
mean 39.8929, which is 39.89 to two places.
"""

from __future__ import annotations

import re

from app.api import chat_voice

AGES = [22, 25, 47, 52, 46, 56, 55, 60, 62, 61, 18, 28, 27, 29, 49, 55, 25, 58, 19, 18, 21, 26, 40, 45,
        50, 54, 23, 46]
QUESTION = "what is the mean of age ??"
MEAN = round(sum(AGES) / len(AGES), 2)

STATS = {
    "data_shape": {"rows": 28, "columns": 3},
    "column_statistics": {
        "age": {"type": "numeric", "null_count": 0, "missing_ratio": 0.0, "total_count": 28, "n_unique": 22,
                "mean": sum(AGES) / 28, "min": min(AGES), "max": max(AGES), "skewness": 0.0},
        "affordibility": {"type": "numeric", "null_count": 0, "missing_ratio": 0.0, "total_count": 28,
                          "n_unique": 2, "mean": 0.5, "min": 0, "max": 1, "skewness": 0.0},
        "bought_insurance": {"type": "numeric", "null_count": 0, "missing_ratio": 0.0, "total_count": 28,
                             "n_unique": 2, "mean": 0.5, "min": 0, "max": 1, "skewness": 0.0},
    },
    "data_quality": {},
}
CTX = {"mode": "entire_dataset", "mode_label": "Entire dataset", "rows_analyzed": 28, "total_rows": 28,
       "is_sampled": False}
ANSWERED_TURN = {
    "avaloka_intent": "statistical_analysis",
    "planner_definition": {"transformations": [{"operation": "mean", "column": "age"}]},
    "coder_definition": {"code": "result = df['age'].mean()"},
    "execution_result": {"status": "success", "output_row_count": 1},
    "output_json": [{"mean_age": MEAN}],
    "verification_report": {"safe_to_present": True, "claims_checked": 1, "claims_seen": 1, "n_problems": 0},
}
DATASETS = [{"alias": "insurance_data__1", "filename": "insurance_data__1.csv", "rows": 28}]

# What the user must never be asked once an answer is on the screen.
CONFIRMATIONS = [
    r"right column", r"did you mean", r"quick sample", r"keep using the whole", r"see the code",
    r"code behind it", r"how I checked", r"What would help you most", r"or move on", r"keep going",
    r"is that (right|correct)", r"correct\?",
]
LABELS = ["(commentary — not checked)", "job for my planner", "I read “"]


def _bubbles(final, **kw):
    prompts = chat_voice.prompts_after_turn(
        final, question=QUESTION, execution_context=CTX, sample_statistics=STATS, datasets=DATASETS, **kw)
    # The UI shows each prompt as one bubble: message, a blank line, question.
    return prompts, [p["message"] + (f"\n\n{p['question']}" if p.get("question") else "") for p in prompts]


def test_the_data_is_the_reported_one():
    assert len(AGES) == 28 and sum(AGES) == 1117 and MEAN == 39.89


def test_an_answered_turn_states_checks_and_asks_one_extension_question():
    prompts, bubbles = _bubbles(ANSWERED_TURN)
    reply = "\n".join(bubbles)
    for pattern in CONFIRMATIONS:
        assert not re.search(pattern, reply, re.I), (pattern, reply)
    for label in LABELS:
        assert label not in reply, (label, reply)
    # Exactly one question mark in the whole reply, and it is in the last bubble.
    assert reply.count("?") == 1, reply
    assert bubbles[-1].rstrip().endswith("?")
    last = prompts[-1]
    assert last["step"] == "result" and last["question"].count("?") == 1
    assert re.search(r"\b(compare|trend|train|model|chart|break ?down)\b", last["question"], re.I), last["question"]
    # Every earlier bubble is a statement: no question, no buttons.
    for p in prompts[:-1]:
        assert "question" not in p and p["quick_replies"] == [], p
    # What was verified is a plain statement from the real report.
    assert "Checked against the data: 1 claim, it matches." in reply
    # Code and chart are passive details, not questions or buttons.
    assert "Details:" in last["message"] and "code" in last["message"] and "chart" in last["message"]
    assert not any(re.search(r"code|chart", r["label"], re.I) for r in last["quick_replies"])


def test_a_partly_checked_answer_says_so_in_one_plain_line():
    final = {**ANSWERED_TURN, "verification_report": {
        "safe_to_present": True, "claims_checked": 2, "claims_seen": 5, "n_problems": 0}}
    _, bubbles = _bubbles(final)
    reply = "\n".join(bubbles)
    assert "Checked against the data: 2 claims, all match. 3 other statements could not be checked." in reply
    assert reply.count("?") == 1


def test_nothing_checked_never_says_checked():
    final = {**ANSWERED_TURN, "verification_report": {
        "safe_to_present": True, "claims_checked": 0, "claims_seen": 0, "n_problems": 0}}
    _, bubbles = _bubbles(final)
    reply = "\n".join(bubbles)
    assert "Not verified: nothing in this answer could be checked against the data." in reply
    assert "Checked against the data" not in reply and "I checked" not in reply


def test_a_missing_verifier_report_is_not_verified_either():
    final = {k: v for k, v in ANSWERED_TURN.items() if k != "verification_report"}
    _, bubbles = _bubbles(final)
    reply = "\n".join(bubbles)
    assert "Not verified" in reply and "Checked against the data" not in reply


def test_a_failed_check_says_so_and_does_not_ask_the_user_to_judge():
    final = {**ANSWERED_TURN, "verification_report": {
        "safe_to_present": False, "claims_checked": 2, "claims_seen": 2, "n_problems": 1}}
    prompts, bubbles = _bubbles(final)
    reply = "\n".join(bubbles)
    assert "Verification failed: 1 of 2 claims did not match the data" in reply
    assert "That's my answer" not in reply
    assert reply.count("?") == 1 and not re.search(r"is (that|this|it) (right|correct)|did you mean", reply, re.I)
    assert prompts[-1]["step"] == "result" and prompts[-1]["question"].startswith("Shall I redo")
    for p in prompts[:-1]:
        assert "question" not in p


# ---------------------------------------------- before an answer: unchanged
def test_a_question_before_anything_ran_is_still_asked():
    """No answer yet (the planner offered options): the clarifying question stays."""
    final = {"avaloka_intent": "clarification",
             "pending_suggestions": ["Mean of age", "Mean of affordibility"]}
    prompts = chat_voice.prompts_after_turn(final, question="what is the mean ??", sample_statistics=STATS)
    assert [p["step"] for p in prompts] == ["understanding"]
    p = prompts[0]
    assert "pin down before I run anything" in p["message"]
    assert p["question"] == "Should I keep `age` in focus for the next steps?" or p["question"].endswith("?")
    assert p["quick_replies"]


def test_no_dataset_selected_still_asks_before_answering():
    final = {"avaloka_intent": "clarification", "pending_suggestions": ["Upload or pick a dataset first"]}
    prompts = chat_voice.prompts_after_turn(final, question=QUESTION)
    assert [p["step"] for p in prompts] == ["understanding"]
    assert prompts[0]["question"].endswith("?") and prompts[0]["quick_replies"]


def test_a_plan_then_go_turn_is_unchanged_before_the_run():
    """The plan is shown, nothing has run: the column check and the plan prompt stay."""
    final = {"avaloka_intent": "statistical_analysis",
             "planner_definition": {"transformations": [{"operation": "mean", "column": "age"}]}}
    prompts = {p["step"]: p for p in chat_voice.prompts_after_turn(
        final, question=QUESTION, sample_statistics=STATS)}
    assert prompts["understanding"]["question"] == "Is `age` the right column for this, or did you mean another?"
    assert "job for my planner" in prompts["understanding"]["message"]
    assert prompts["plan"]["question"].endswith("?")
    assert "result" not in prompts
