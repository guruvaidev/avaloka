"""A model sentence the claim verifier cleared carries no commentary label.

Owner ruling (1.7), a change to the 2.0 c-strict contract: "cleared" means the
verifier resolved a claim in that sentence against the data and it matched.
Everything else a model wrote -- a sentence nothing checked, one the check
could not settle, one it flagged -- keeps " (commentary — not checked)".
Nothing is ever cleared unless a check ran.
"""

from __future__ import annotations

import re
from pathlib import Path

from langchain_core.messages import AIMessage

from app.agents.claim_verifier import presentable_segments, verify_claims
from app.api import chat_voice, reply_segments as rs

EVIDENCE = {"output_json": [{"mean_age": 39.89}]}
LABEL = rs.COMMENTARY_SUFFIX


def _turn(narrative: str, evidence=EVIDENCE):
    report = verify_claims(narrative, evidence).as_dict()
    segs = presentable_segments(narrative, report)
    return report, segs, rs.render(segs)


def _kinds(segs):
    return [(s["text"], s["kind"]) for s in segs if s["text"].strip()]


def test_a_cleared_sentence_has_no_label_and_an_unchecked_one_keeps_it():
    report, segs, reply = _turn("The mean age is 39.89. Customers skew young.")
    assert report["cleared_claims"] == ["The mean age is 39.89."]
    assert _kinds(segs) == [("The mean age is 39.89.", "cleared"), ("Customers skew young.", "commentary")]
    assert reply == f"The mean age is 39.89. Customers skew young.{LABEL}"
    rs.check(reply, segs)


def test_a_failed_claim_is_not_cleared_and_what_stays_keeps_the_label():
    report, segs, reply = _turn("The mean age is 41.5. Customers skew young.")
    assert "cleared_claims" not in report                      # nothing matched
    assert all(s["kind"] != "cleared" for s in segs)
    assert "41.5" not in reply                                  # the failed claim is held back
    assert f"Customers skew young.{LABEL}" in reply


def test_a_matching_sentence_beside_a_failed_one_is_cleared_and_the_failed_one_is_not_shown_as_checked():
    narrative = "The mean age is 39.89. The maximum age is 77."
    report, segs, reply = _turn(narrative, {"output_json": [{"mean_age": 39.89, "max_age": 62}]})
    assert report["n_problems"] == 1
    assert ("The mean age is 39.89.", "cleared") in _kinds(segs)
    assert "77" not in reply


def test_nothing_is_cleared_unless_a_check_ran():
    # Nothing to check: no claim carries a figure or a judgement.
    report, segs, reply = _turn("Customers skew young. Older buyers are rarer.")
    assert report["claims_checked"] == 0 and "cleared_claims" not in report
    assert {s["kind"] for s in segs if s["text"].strip()} == {"commentary"}
    assert reply.count(LABEL) == 2
    # No report at all (the verifier did not run).
    segs = presentable_segments("The mean age is 39.89.", None)
    assert {s["kind"] for s in segs} == {"commentary"}
    # A report that lists a cleared claim for a turn that was not an analysis.
    report = {"cleared_claims": ["The mean age is 39.89."], "analysis": "failed", "claims_checked": 1}
    assert {s["kind"] for s in presentable_segments("The mean age is 39.89.", report)} == {"commentary"}


def test_a_client_cannot_clear_a_sentence_by_the_text_alone():
    """The same words, a report that cleared something else: still labelled."""
    report = {"cleared_claims": ["Something else entirely."], "claims_checked": 1, "claims_seen": 1}
    segs = presentable_segments("The mean age is 39.89.", report)
    assert [s["kind"] for s in segs] == ["commentary"]


def test_cleared_survives_the_message_and_the_thread_history():
    _, segs, reply = _turn("The mean age is 39.89. Customers skew young.")
    msg = rs.as_message(segs)
    assert isinstance(msg, AIMessage) and msg.content == reply
    assert [s["kind"] for s in rs.of_message(msg) if s["text"].strip()] == ["cleared", "commentary"]
    assert rs.unmarked(msg) == "The mean age is 39.89. Customers skew young."


def test_the_pre_run_plan_step_names_still_carry_the_label():
    """Unchanged: nothing ran, nothing was checked, so a model's step names are labelled."""
    final = {"avaloka_intent": "statistical_analysis",
             "planner_definition": {"transformations": [{"operation": "mean", "column": "age"}]}}
    plan = next(p for p in chat_voice.prompts_after_turn(final, question="what is the mean of age ??")
                if p["step"] == "plan")
    assert plan["message"].endswith("(commentary — not checked)")
    assert [s["kind"] for s in plan["message_segments"]] == ["plain", "commentary"]


def test_the_ui_client_accepts_the_kind_and_the_python_suffix_is_unchanged():
    ts = (Path(__file__).resolve().parents[1] / "ui/src/lib/reply-segments.ts").read_text()
    assert re.search(r'type ReplySegmentKind = "plain" \| "commentary" \| "cleared"', ts)
    assert 'kind !== "cleared"' in ts
    assert f'COMMENTARY_SUFFIX = "{LABEL}"' in ts
