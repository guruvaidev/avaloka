"""The route classifier must not read the 'Analysis fidelity' boilerplate.

With no dataset and no history that six-line block was the only "dataset
context" the router saw, and a 3B local model took it for a training request
(granite4:3b sent 'what can you help me with?' to train_model in about one run
in four at temperature 0.2). The planner prompts still need the block, so only
the router's copy of csv_info drops it.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

import app.agents.planner as planner

BLOCK_MARKERS = ("Analysis fidelity", "Resolved analysis source", "Dataset size bytes")
_REAL_CLASSIFIER = planner._classify_planner_route


class _Capture:
    """Fake chat model: records every prompt it is sent and answers a route."""

    def __init__(self, content='{"route": "continue_planning"}'):
        self.content = content
        self.prompts = []

    def invoke(self, prompt, *a, **k):
        self.prompts.append(prompt)
        return AIMessage(content=self.content)

    def __call__(self, prompt, *a, **k):
        return self.invoke(prompt)


def _text(prompt):
    msgs = prompt.to_messages() if hasattr(prompt, "to_messages") else prompt
    return "\n".join(getattr(m, "content", str(m)) for m in msgs)


def _quiet(monkeypatch):
    monkeypatch.setattr(planner, "llm", object())
    for name in ("_seed_ray_fields", "_seed_infra_request_if_needed"):
        monkeypatch.setattr(planner, name, lambda *a, **k: None, raising=False)


def _run(question, **extra):
    state = {"user_id": "u1", "messages": [HumanMessage(content=question)]}
    state.update(extra)
    return planner.plan_etl_job(state)


@pytest.fixture
def router_args(monkeypatch):
    """The csv_info the planner hands the router; 'train_model' ends the turn early."""
    calls = []

    def fake_route(user_input, csv_info):
        calls.append((user_input, csv_info))
        return "train_model"

    _quiet(monkeypatch)
    monkeypatch.setattr(planner, "_classify_planner_route", fake_route)
    return calls


@pytest.fixture
def routing_model(monkeypatch):
    """The real classifier, with a fake model that records what it is sent."""
    cap = _Capture()
    _quiet(monkeypatch)
    monkeypatch.setattr(planner, "llm", cap)
    monkeypatch.setattr(planner, "_classify_planner_route", _REAL_CLASSIFIER)
    monkeypatch.setattr(planner, "_routing_llm", lambda: cap)
    return cap


def test_router_input_has_no_fidelity_block_without_a_dataset(router_args):
    _run("what can you help me with?")
    assert router_args, "the router was never consulted"
    for marker in BLOCK_MARKERS:
        assert marker not in router_args[0][1], router_args[0][1]


def test_the_exact_classifier_prompt_for_a_general_question_has_no_block(routing_model):
    _run("what can you help me with?")
    first = [p for p in routing_model.prompts if "Classify the user's immediate request" in _text(p)]
    assert first, "the classifier never called the model"
    sent = _text(first[0])
    assert "what can you help me with?" in sent
    for marker in BLOCK_MARKERS:
        assert marker not in sent, sent


def test_router_input_keeps_the_dataset_context(router_args):
    _run("train a model on this",
         uploaded_csv_columns=["age", "income"],
         uploaded_csv_preview=[{"age": 1, "income": 2}],
         data_source_location="/data/x.csv",
         analysis_fidelity="entire_dataset")
    info = router_args[0][1]
    assert "Uploaded CSV has columns: ['age', 'income']" in info
    assert "CSV path: /data/x.csv" in info
    assert "Analysis fidelity" not in info


def test_the_planner_prompt_still_carries_the_block(routing_model):
    """The turn goes on to the planning prompt, which must still be told the fidelity."""
    _run("what can you help me with?", analysis_fidelity="entire_dataset")
    planning = [_text(p) for p in routing_model.prompts
                if "Classify the user's immediate request" not in _text(p)]
    assert any("Analysis fidelity: entire_dataset" in t for t in planning), (
        "no planner-side prompt carried the block; saw %d prompts" % len(routing_model.prompts))
