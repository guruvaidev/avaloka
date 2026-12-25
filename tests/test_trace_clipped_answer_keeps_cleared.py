"""The trace's "write the answer" step clips a long answer to 1200 characters.
A clipped answer keeps each sentence's own kind: a sentence the verifier
cleared is part of the answer (no label), real commentary stays commentary."""

from __future__ import annotations

from langchain_core.messages import AIMessage

from app.api import reply_segments as rs
from app.trace.describe import describe_step


def _answer(segments):
    msg = rs.message(segments)
    assert isinstance(msg, AIMessage)
    return describe_step("narrate_result", {}, {"messages": [msg]})["calculation"]


def test_a_clipped_answer_keeps_cleared_sentences_and_commentary_apart():
    cleared = rs.segment("The mean age is 39.89.", rs.CLEARED)
    tail = " ".join(f"Customers in group {i} skew young." for i in range(80))   # > 1200 chars
    answer = _answer([cleared, rs.segment(" ", rs.PLAIN), *rs.commentary(tail)])
    assert len(answer["answer"]) == 1200 and answer["answer"].endswith("…")
    segs = answer["answer_segments"]
    assert segs[0] == {"text": "The mean age is 39.89.", "kind": "cleared"}
    assert rs.text_of(segs) == answer["answer"]
    assert any(s["kind"] == "commentary" for s in segs[1:])
    assert not any(s["kind"] == "cleared" for s in segs[1:])
    rs.check(rs.render(segs), segs)


def test_an_unclipped_answer_is_unchanged_and_a_fully_plain_clip_stays_plain():
    segs = [rs.segment("The mean age is 39.89.", rs.CLEARED)]
    assert _answer(segs)["answer_segments"] == segs
    long_plain = [rs.segment("Rows: 12. " * 200, rs.PLAIN)]
    out = _answer(long_plain)["answer_segments"]
    assert {s["kind"] for s in out} == {"plain"}
