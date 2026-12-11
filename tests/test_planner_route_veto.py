"""A train_model answer is vetoed for an analysis request that names a column.

granite4:3b sent requests like 'show the average income by region' to model
training. The rule can only turn train_model into continue_planning.
"""
import pytest
from langchain_core.messages import AIMessage, HumanMessage

import app.agents.planner as planner

COLUMNS = ["age", "income", "region", "churn"]
SINGLE = {"uploaded_csv_columns": COLUMNS}
MULTI = {"multi_dataset_state": [{"alias": "x.csv", "dataset_id": "d1", "columns": COLUMNS}]}


class _Model:
    def invoke(self, *a, **k):
        return AIMessage(content="ok")

    __call__ = invoke


@pytest.fixture(autouse=True)
def router_says_train(monkeypatch):
    monkeypatch.setattr(planner, "llm", _Model())
    monkeypatch.setattr(planner, "_routing_llm", lambda: _Model())
    # Without this the plan gate clears enable_training and every veto test
    # would pass with no veto at all.
    monkeypatch.setattr(planner, "_premium_allowed", lambda *a, **k: True)
    for name in ("_seed_ray_fields", "_seed_infra_request_if_needed"):
        monkeypatch.setattr(planner, name, lambda *a, **k: None)
    monkeypatch.setattr(planner, "_classify_planner_route", lambda *a: "train_model")


def _trains(question, dataset):
    state = {"user_id": "u1", "messages": [HumanMessage(content=question)], **dataset}
    return bool(planner.plan_etl_job(state).get("enable_training"))


@pytest.mark.parametrize("dataset", [SINGLE, MULTI], ids=["single_upload", "multi_dataset"])
def test_analysis_on_a_named_column_does_not_train(dataset):
    assert not _trains("show the average income by region", dataset)


@pytest.mark.parametrize("question", [
    "train a model to predict churn",
    "drop age and then fit a classifier on churn",
    "show which model best explains income",  # analysis verb, but a training cue
    "what drives churn",                      # column, no analysis verb
    "show me the average",                    # analysis verb, no column
    "plot the percentage of agents",          # 'age' only inside another word
])
def test_everything_else_keeps_the_router_answer(question):
    assert _trains(question, SINGLE)


def test_no_dataset_keeps_the_router_answer():
    assert _trains("show the average income by region", {})


def test_the_appended_analysis_context_is_not_read_as_the_users_words():
    question = ("show the average income\n\n[Analysis context] Current dataset: "
                "model_training_data.csv")
    assert not _trains(question, SINGLE)
