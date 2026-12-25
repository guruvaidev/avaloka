"""A data transfer writes to a database: no verdict and no passed gates, no run.

No model is called.
"""
import pytest
from langchain_core.messages import AIMessage

from app.agents.data_transfer_agent import daft_validator as DV
from app.agents.data_transfer_agent import data_transfer_agent as DTA


class _Reviewer:
    """Replies in order, repeating the last; an exception instance is raised."""

    def __init__(self, *replies):
        self.replies = list(replies)
        self.calls = 0

    def invoke(self, *args, **kwargs):
        self.calls += 1
        reply = self.replies.pop(0) if len(self.replies) > 1 else self.replies[0]
        if isinstance(reply, Exception):
            raise reply
        return AIMessage(content=reply)


# -- transfers -----------------------------------------------------------------

@pytest.mark.parametrize("replies", [
    (RuntimeError("503"),),
    ("looks fine",),
    ('{"is_logically_correct": "false", "rationale": "drops rows"}',),
    ('{"is_logically_correct": "maybe"}',),
])
def test_a_transfer_is_not_approved_without_a_verdict(monkeypatch, replies):
    monkeypatch.setattr(DV, "validator_llm", _Reviewer(*replies))
    out = DV.logical_semantic_validator_node({"generated_code": "x", "user_prompt": "p"})
    assert out["logical_semantic_error"] is True


def test_one_bad_reply_is_retried_before_the_transfer_is_refused(monkeypatch):
    reviewer = _Reviewer(RuntimeError("503"), '{"is_logically_correct": true}')
    monkeypatch.setattr(DV, "validator_llm", reviewer)
    out = DV.logical_semantic_validator_node({"generated_code": "x", "user_prompt": "p"})
    assert out["logical_semantic_error"] is False and reviewer.calls == 2


def test_advisory_mode_proceeds_and_warns_when_there_is_no_verdict(monkeypatch):
    monkeypatch.setenv(DV.STRICT_LOGIC_ENV, "0")
    monkeypatch.setattr(DV, "validator_llm", _Reviewer("looks fine"))
    out = DV.logical_semantic_validator_node({"generated_code": "x", "user_prompt": "p"})
    assert out["logical_semantic_error"] is False
    assert "could not run" in out["logical_review_feedback"]


def _transfer(monkeypatch, codes):
    """The real generation pipeline; the first run fails so a repair is needed."""
    executed: list = []
    queue = list(codes)

    def run(state):
        executed.append(state["coder_definition"]["generated_code"])
        state["coder_definition"]["execution_error"] = "first run fails" if len(executed) == 1 else None
        return state

    def coder(definition):
        return {"generated_code": queue.pop(0) if len(queue) > 1 else queue[0],
                "code_validation_feedback": None}

    monkeypatch.setattr(DTA, "execution_agent_node_local", run)
    monkeypatch.setattr(DTA, "daft_coder_node", coder)
    for name in ("daft_pseudocode_node", "daft_retrieval_node", "empty_source_guard_node"):
        monkeypatch.setattr(DTA, name, lambda definition: {})
    monkeypatch.setattr(DTA, "sanitize_user_prompt_for_transformations", lambda prompt, llm: prompt)
    monkeypatch.setattr(DV, "validator_llm", _Reviewer('{"is_logically_correct": true}'))
    final = DTA.daft_code_generation_pipeline(
        {"coder_definition": {"user_prompt": "p", "source_schema": {"amt": "int64"}}})
    return final["coder_definition"], executed


_T_GOOD = "def transform_data(df):\n    return df.where(df['amt'] > 0)"
_T_BAD = "def transform_data(df):\n    return df.where(df['no_such_column'] > 0)"


@pytest.mark.parametrize("bad", [_T_BAD, "def transform_data(df:\n    return df"], ids=["schema", "syntax"])
def test_a_repair_that_fails_a_gate_is_never_executed(monkeypatch, bad):
    definition, executed = _transfer(monkeypatch, [_T_GOOD, bad])
    assert len(executed) == 1
    assert definition.get("static_semantic_error") or definition.get("syntax_error")


def test_a_repair_that_fails_a_gate_is_repaired_again(monkeypatch):
    definition, executed = _transfer(monkeypatch, [_T_GOOD, _T_BAD, _T_GOOD])
    assert len(executed) == 2 and not any("no_such_column" in c for c in executed)
    assert not definition.get("static_semantic_error") and not definition.get("execution_error")
