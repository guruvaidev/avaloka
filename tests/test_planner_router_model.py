"""INFERENCE_ROUTER_MODEL: off by default, local only, route classifier only."""
import pytest
from langchain_core.messages import AIMessage
from langchain_core.outputs import ChatGeneration, ChatResult
from langchain_core.runnables import RunnableLambda
from langchain_openai import ChatOpenAI

import app.agents.planner as planner


def _says(route):
    return RunnableLambda(lambda _: AIMessage(content='{"route": "%s"}' % route))


class _Server(ChatOpenAI):
    """A local server that has the chat model and not the router tag."""

    def _generate(self, messages, *a, **k):
        if self.model_name != "chat-tag:3b":
            raise RuntimeError("model not found")
        message = AIMessage(content='{"route": "train_model"}')
        return ChatResult(generations=[ChatGeneration(message=message)])


def _chat():
    return _Server(model="chat-tag:3b", api_key="x", base_url="http://localhost:11434/v1")


@pytest.fixture
def local(monkeypatch):
    monkeypatch.setattr(planner, "_PLANNER_PROVIDER", "local")
    monkeypatch.setattr(planner, "llm", _chat())
    monkeypatch.delenv("INFERENCE_ROUTER_MODEL", raising=False)


def test_unset_builds_no_router(local):
    assert planner._build_router_llm() is None


def test_set_builds_the_named_model_on_the_local_server(local, monkeypatch):
    monkeypatch.setenv("INFERENCE_ROUTER_MODEL", "router-tag:1b")
    router = planner._build_router_llm()
    assert router.runnable.model_name == "router-tag:1b"
    assert router.runnable.openai_api_base == "http://localhost:11434/v1"
    assert planner.llm.model_name == "chat-tag:3b"
    assert [h.model for h in router.runnable.callbacks] == ["router-tag:1b"]


def test_ignored_off_the_local_provider(local, monkeypatch):
    monkeypatch.setenv("INFERENCE_ROUTER_MODEL", "router-tag:1b")
    monkeypatch.setattr(planner, "_PLANNER_PROVIDER", "openrouter")
    assert planner._build_router_llm() is None


def test_the_classifier_asks_the_router(local, monkeypatch):
    monkeypatch.setattr(planner, "_router_llm", _says("train_model"))
    assert planner._classify_planner_route("train a model", "") == "train_model"


def test_a_failing_router_falls_back_to_the_planner_model(local, monkeypatch):
    monkeypatch.setenv("INFERENCE_ROUTER_MODEL", "never-pulled:1b")
    monkeypatch.setattr(planner, "_router_llm", planner._build_router_llm())
    assert planner._classify_planner_route("train a model", "") == "train_model"
