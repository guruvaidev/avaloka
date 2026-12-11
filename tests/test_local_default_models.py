"""The local provider's default is Granite 4.0 3B; gpt-oss-20b is the quality option.

Qwen models are not approved as a default. This file pins the names, the
absence of any Qwen default anywhere a default ships, the licence record of
both models, and that neither model is ever handed a cloud backup by the local
provider (the rule in tests/test_local_never_cloud.py, restated for the two
tags that now ship, which are Ollama tags rather than OpenRouter ids).
"""

from __future__ import annotations

import os

import pytest

from app.core import inference
from tests.test_local_model_licence import (LOCAL_MODEL_LICENCES, PERMITTED_LICENCES,
                                            _shipped_local_models)

DEFAULT = "granite4:3b"
QUALITY = "gpt-oss:20b"

FAKE_KEYS = {
    "OPENROUTER_API_KEY": "sk-or-fake-not-a-key",
    "GROQ_API_KEY": "gsk-fake-not-a-key",
    "GROQ_API_KEY_PLANNING_AGENT": "gsk-fake-not-a-key",
    "GROQ_API_KEY_CODING_AGENT": "gsk-fake-not-a-key",
    "OPENAI_API_KEY": "sk-fake-not-a-key",
}


@pytest.fixture
def clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("INFERENCE_", "AVALOKA_", "OPENAI_", "GROQ_", "OPENROUTER_")):
            monkeypatch.delenv(name)
    for name, value in FAKE_KEYS.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def _build(tier="large"):
    return inference.build_chat_model(role="planning", agent="PLANNER", tier=tier,
                                      groq_model="openai/gpt-oss-120b", groq_api_key=None)


def test_the_default_is_granite_and_gpt_oss_is_the_quality_option():
    assert inference.DEFAULT_LOCAL_MODEL == DEFAULT
    assert inference.QUALITY_LOCAL_MODEL == QUALITY
    assert inference._PROVIDER_MODEL_DEFAULTS[inference.LOCAL] == {"large": DEFAULT, "small": DEFAULT}


def test_the_laptop_fallback_is_the_default_model():
    from app.core.model_fallback import LOCAL_MODEL_LAPTOP

    assert LOCAL_MODEL_LAPTOP == DEFAULT


def test_no_shipped_local_default_is_a_qwen_model():
    shipped = _shipped_local_models()
    assert shipped, "the scan found no shipped defaults"
    qwen = {where: tag for where, tag in shipped.items() if "qwen" in tag.lower()}
    assert not qwen, f"a Qwen model ships as a default: {qwen}"


@pytest.mark.parametrize("tag", [DEFAULT, QUALITY, "openai/gpt-oss-20b"])
def test_each_shipped_model_has_an_apache_record(tag):
    assert LOCAL_MODEL_LICENCES[tag] == "Apache-2.0"
    assert LOCAL_MODEL_LICENCES[tag] in PERMITTED_LICENCES


@pytest.mark.parametrize("alias", ["local", "ollama", "vllm", "kind"])
def test_the_local_provider_serves_granite_with_no_backup_by_default(clean_env, alias):
    clean_env.setenv("INFERENCE_PROVIDER", alias)
    for tier in ("large", "small"):
        llm = _build(tier)
        assert llm is not None and llm.model_name == DEFAULT
        assert not getattr(llm, "fallbacks", None)


@pytest.mark.parametrize("alias", ["local", "ollama", "vllm", "kind"])
def test_the_local_provider_serving_the_quality_option_gets_no_backup_either(clean_env, alias):
    clean_env.setenv("INFERENCE_PROVIDER", alias)
    clean_env.setenv("INFERENCE_LOCAL_MODEL_LARGE", QUALITY)
    clean_env.setenv("INFERENCE_LOCAL_MODEL_SMALL", QUALITY)
    for tier in ("large", "small"):
        llm = _build(tier)
        assert llm is not None and llm.model_name == QUALITY
        assert not getattr(llm, "fallbacks", None)


# --- reasoning effort -------------------------------------------------------

def _local(clean_env, model=None):
    clean_env.setenv("INFERENCE_PROVIDER", "local")
    if model:
        clean_env.setenv("INFERENCE_LOCAL_MODEL_LARGE", model)
        clean_env.setenv("INFERENCE_LOCAL_MODEL_SMALL", model)
    return _build()


@pytest.mark.parametrize("tag", ["gpt-oss:20b", "gpt-oss-20b", "openai/gpt-oss-20b", "GPT-OSS:20B"])
def test_a_local_gpt_oss_tag_is_sent_reasoning_effort_low(clean_env, tag):
    llm = _local(clean_env, tag)
    assert llm.reasoning_effort == "low"
    assert llm._default_params["reasoning_effort"] == "low"


@pytest.mark.parametrize("tag", [DEFAULT, "gemma4:e4b", "gemma3:4b", "deepseek-r1:32b", "llama3.1:8b"])
def test_a_local_model_without_gpt_oss_reasoning_is_sent_no_effort(clean_env, tag):
    llm = _local(clean_env, tag)
    assert llm.reasoning_effort is None
    assert "reasoning_effort" not in llm._default_params


def test_the_default_local_model_is_sent_no_effort(clean_env):
    llm = _local(clean_env)
    assert llm.model_name == DEFAULT and llm.reasoning_effort is None


def test_the_effort_can_be_raised_for_the_quality_option(clean_env):
    clean_env.setenv("INFERENCE_LOCAL_REASONING_EFFORT", "medium")
    assert _local(clean_env, QUALITY).reasoning_effort == "medium"


def test_one_definition_of_which_models_reason():
    """inference, the planner and model_fallback share one prefix list."""
    from app.core import model_fallback, reasoning_models
    from app.core.agent_llm import REASONING_MODEL_PREFIXES

    assert inference.REASONING_MODEL_PREFIXES is reasoning_models.REASONING_MODEL_PREFIXES
    assert REASONING_MODEL_PREFIXES is reasoning_models.REASONING_MODEL_PREFIXES
    assert model_fallback._REASONING_MODEL_PREFIXES is reasoning_models.REASONING_MODEL_PREFIXES
    assert model_fallback._accepts_reasoning_kwargs("gpt-oss:20b")
    assert not model_fallback._accepts_reasoning_kwargs(DEFAULT)


# --- the Ollama pod ----------------------------------------------------------

def _gib(text):
    assert text.endswith("Gi"), text
    return int(text[:-2])


def test_the_ollama_pod_is_sized_for_granite_not_for_gpt_oss():
    import yaml
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    chart = yaml.safe_load((root / "deploy/helm/avaloka/values.yaml").read_text())["localLLM"]
    pods = [d for d in yaml.safe_load_all((root / "deploy/inference/ollama-cpu.yaml").read_text())
            if (d or {}).get("kind") == "Deployment"]
    manifest = pods[0]["spec"]["template"]["spec"]["containers"][0]
    for res in (chart["ollama"]["resources"], manifest["resources"]):
        request, limit = _gib(res["requests"]["memory"]), _gib(res["limits"]["memory"])
        # Measured resident memory of granite4:3b at the 32k context served is 5 GB.
        assert 5 < request <= 8 and limit <= 12 and request <= limit
    assert chart["model"] == chart["servedModelName"] == DEFAULT
    assert chart["ollama"]["contextLength"] == "32768"
    env = {e["name"]: e["value"] for e in manifest["env"]}
    assert env["MODEL"] == DEFAULT and env["OLLAMA_CONTEXT_LENGTH"] == "32768"


def test_the_docs_name_granite_as_the_default_and_gpt_oss_as_quality():
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    readme = (root / "deploy/inference/README.md").read_text()
    assert "Default: `granite4:3b`" in readme and "Quality option: `gpt-oss:20b`" in readme
    install = (root / "docs/INSTALL.md").read_text()
    assert "`granite4:3b`, the default local model" in install
    assert "gpt-oss:20b`, the quality option" in install
    env = (root / ".env.example").read_text()
    assert "Default is granite4:3b" in env and "Quality option: gpt-oss:20b" in env
    notice = (root / "NOTICE").read_text()
    assert notice.index("Granite 4.0 3B (Ollama: granite4:3b, the default)") < notice.index("the quality option")


#: Ollama tags whose ``ollama show`` capabilities list "tools" (read 2026-12-06):
#: gemma4:e4b (completion, vision, audio, tools, thinking), granite4:3b (completion,
#: tools), gpt-oss:20b (completion, tools, thinking). A real tool-call turn through
#: the local provider returned a structured call for all three. gemma3:4b is NOT
#: one: Ollama answers HTTP 400 to any request carrying tools.
TOOL_CALLING_TAGS = {"gemma4:e4b", "granite4:3b", "gpt-oss:20b"}


def test_the_quickstart_default_model_can_call_tools():
    """The chat turn dispatches entirely through tools, so a quickstart model that
    cannot call them fails every turn. Compose and the script must also agree."""
    import re
    from pathlib import Path

    root = Path(__file__).resolve().parents[1]
    compose = re.search(r"INFERENCE_LOCAL_MODEL:\s*\$\{INFERENCE_LOCAL_MODEL:-([^}]+)\}",
                        (root / "docker-compose.quickstart.yml").read_text()).group(1)
    script = (root / "scripts/quickstart.sh").read_text()
    written = set(re.findall(r"INFERENCE_LOCAL_MODEL=([\w.:/-]+)", script))
    fallback = set(re.findall(r"model:-([\w.:/-]+)\}", script))
    assert {compose} == written == fallback, (compose, written, fallback)
    assert compose in TOOL_CALLING_TAGS, f"{compose} is not a known tool-calling tag"
