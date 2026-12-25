"""avaloka.recipes.ask: rules first, a model only when they are unsure, never a row to it."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from avaloka.recipes import Verdict
from avaloka.recipes.ask import answer


@pytest.fixture()
def csv(tmp_path):
    rng = np.random.default_rng(3)
    n = 200
    p = tmp_path / "s.csv"
    pd.DataFrame({"region": rng.choice(["north", "south"], n),
                  "date": pd.date_range("2024-01-01", periods=n, freq="D").strftime("%Y-%m-%d"),
                  "revenue": np.round(rng.lognormal(4, 0.5, n), 2),
                  "secret_name": [f"person-{i}" for i in range(n)]}).to_csv(p, index=False)
    return p


class _Client:
    def __init__(self, reply):
        self.reply, self.calls = reply, []

    def complete(self, system, prompt, *, max_tokens=300):
        self.calls.append((system, prompt))
        return self.reply


def test_a_confident_question_never_calls_the_model(csv):
    client = _Client("{}")
    result, intent = answer(csv, "how does revenue trend by month?", client=client)
    assert result.verdict in (Verdict.PASS, Verdict.QUALIFIED) and intent.source == "heuristic"
    assert client.calls == []


UNSURE_BUT_ANSWERABLE_2 = "describe revenue and trend"   # cued twice, rules unsure


def test_an_unsure_question_asks_the_model_and_the_model_never_sees_a_row(csv):
    reply = json.dumps({"recipe": "describe", "params": {"measure": "revenue"}, "confidence": 0.9, "flags": []})
    client = _Client(reply)
    result, intent = answer(csv, UNSURE_BUT_ANSWERABLE_2, client=client)
    assert client.calls, "the heuristics were unsure; the model should have been asked"
    sent = " ".join(system + prompt for system, prompt in client.calls)
    assert "person-1" not in sent and "north" not in sent        # no cell value reaches the model
    assert "revenue" in sent                                      # column names and roles do
    assert intent.source == "model" and result.recipe_id == "describe"


def test_a_model_that_answers_nonsense_falls_back_to_the_rules(csv):
    result, intent = answer(csv, "how does revenue trend by month?", client=_Client("not json"))
    assert intent.source == "heuristic" and result.recipe_id == "trend"


def test_a_model_that_raises_does_not_take_the_analysis_down(csv):
    class Boom:
        def complete(self, *a, **k):
            raise RuntimeError("model is down")

    result, _ = answer(csv, "how does revenue trend by month?", client=Boom())
    assert result.verdict in (Verdict.PASS, Verdict.QUALIFIED)


def test_two_questions_in_one_are_refused_not_half_answered(csv):
    result, _ = answer(csv, "how does revenue trend by month? and also which region is biggest?")
    assert result.verdict is Verdict.REFUSE and result.reason == "unsupported_question" and result.report is None


def test_a_clarify_answer_binds_the_parameter(csv, tmp_path):
    p = tmp_path / "two.csv"
    pd.read_csv(csv).assign(units=1).to_csv(p, index=False)
    asked, _ = answer(p, "how does it trend over time?")
    assert asked.verdict is Verdict.ASK
    done, _ = answer(p, "how does it trend over time?",
                     clarify={"parameter": asked.ask.parameter, "option": asked.ask.options[0]})
    assert done.verdict in (Verdict.PASS, Verdict.QUALIFIED) and done.report


@pytest.mark.parametrize("question, recipe", [
    ("compare revenue by region", "segment"),
    ("compare revenue across regions", "segment"),
    ("compare this month against last month", "compare_periods"),
])
def test_compare_by_a_group_is_a_breakdown_not_a_before_and_after(csv, question, recipe):
    result, _ = answer(csv, question)
    assert result.recipe_id == recipe


class _Stalls:
    """A model that hangs; the event lets the test release the daemon thread at the end."""

    def __init__(self):
        import threading
        self.release, self.calls = threading.Event(), 0

    def complete(self, system, prompt, *, max_tokens=300):
        self.calls += 1
        self.release.wait(30)
        return None


UNSURE_BUT_ANSWERABLE = "describe revenue and trend"   # rules: trend, confidence 0.5


def test_a_stalled_model_costs_its_own_deadline_not_the_analysis(csv):
    import time
    from avaloka.recipes.budget import Budget
    stall = _Stalls()
    try:
        # the analysis's own clock (2 s) is shorter than the stall: only a model call that is
        # outside that clock and bounded by its own deadline lets the rules' answer through
        t0 = time.monotonic()
        result, intent = answer(csv, UNSURE_BUT_ANSWERABLE, client=stall, intent_timeout=0.5,
                                budget=Budget(wall_clock_s=2.0))
        assert time.monotonic() - t0 < 5
        assert stall.calls == 1, "one attempt, no retry"
        assert intent.source == "heuristic" and result.verdict in (Verdict.PASS, Verdict.QUALIFIED)
    finally:
        stall.release.set()


def test_the_model_deadline_comes_from_the_environment(monkeypatch):
    from avaloka.recipes.ask import intent_timeout_s
    assert intent_timeout_s() == 8.0
    monkeypatch.setenv("AVALOKA_INSTANT_INTENT_TIMEOUT_S", "3")
    assert intent_timeout_s() == 3.0
    monkeypatch.setenv("AVALOKA_INSTANT_INTENT_TIMEOUT_S", "nope")
    assert intent_timeout_s() == 8.0


@pytest.mark.parametrize("question", ["What is the meaning of life?", "Write me a poem about the sea", "asdf qwer zxcv"])
def test_an_off_topic_question_is_refused_whatever_the_model_says(csv, question):
    client = _Client(json.dumps({"recipe": "profile", "params": {}, "confidence": 0.9, "flags": []}))
    result, _ = answer(csv, question, client=client)
    assert result.verdict is Verdict.REFUSE and result.refusal.reason == "unsupported_question"
    assert client.calls == [], "nothing points at the file or an analysis: the model is not asked"


def test_a_question_no_rule_cues_is_refused_even_when_it_names_a_column(csv):
    client = _Client(json.dumps({"recipe": "describe", "params": {"measure": "revenue"}, "confidence": 0.9, "flags": []}))
    result, _ = answer(csv, "tell me about revenue", client=client)
    assert result.verdict is Verdict.REFUSE and client.calls == []
