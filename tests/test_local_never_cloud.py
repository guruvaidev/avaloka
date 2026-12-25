"""A local model never gets a cloud backup.

``build_chat_model`` attached the OpenRouter backup to any non-OpenRouter model
whose NAME OpenRouter also knows. A local server serving ``openai/gpt-oss-20b``
therefore carried a cloud client, holding the same prompt (table schemas, sample
rows), whenever ``OPENROUTER_API_KEY`` was set. A local provider gets no backup,
whatever the model is called and whichever keys are set.

Each agent factory is built and called in a child process whose socket module
refuses, and records, anything not on this machine (tests/local_egress/probe.py),
while the local model is failing.
"""
from __future__ import annotations

import ast
import functools
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path

import pytest

from app.core import inference
from app.core.model_fallback import OPENROUTER_EQUIVALENTS

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests" / "local_egress" / "probe.py"

FAKE_KEYS = {
    "OPENROUTER_API_KEY": "sk-or-fake-not-a-key",
    "GROQ_API_KEY": "gsk-fake-not-a-key",
    "GROQ_API_KEY_PLANNING_AGENT": "gsk-fake-not-a-key",
    "GROQ_API_KEY_CODING_AGENT": "gsk-fake-not-a-key",
    "OPENAI_API_KEY": "sk-fake-not-a-key",
}


@functools.lru_cache(maxsize=None)
def _probe_cached(mode: str, settings: tuple) -> str:
    with tempfile.TemporaryDirectory() as home:
        env = {
            "PATH": os.environ.get("PATH", ""),
            "HOME": home,
            "TMPDIR": home,
            "MLFLOW_DISABLE_AGENT_HINT": "1",
            "HF_HUB_OFFLINE": "1",
            "LANGSMITH_TRACING": "false",
            **FAKE_KEYS,
            **dict(settings),
        }
        done = subprocess.run(
            [sys.executable, str(PROBE), str(ROOT), mode],
            env=env, cwd=home, capture_output=True, text=True, timeout=600,
        )
    assert done.returncode == 0, done.stderr[-4000:]
    return done.stdout.strip().splitlines()[-1]


def probe(mode: str, **settings: str) -> dict:
    return json.loads(_probe_cached(mode, tuple(sorted(settings.items()))))


def _assert_stayed_local(entry: dict, *, mode: str) -> None:
    label = f"{entry['agent']}: {entry}"
    assert entry.get("built"), label
    assert entry["backups"] == [], label
    assert entry["attempts"] == [], label
    assert "answered" not in entry["outcomes"], label
    if mode == "503":
        assert entry["local_requests"] >= 2, label  # the local server really was asked


@pytest.mark.parametrize("mode,model", [
    ("503", "openai/gpt-oss-20b"),
    ("closed", "openai/gpt-oss-120b"),
    ("oserror", "openai/gpt-oss-20b"),
])
def test_no_agent_leaves_the_machine_when_the_local_server_fails(mode, model):
    report = probe(mode, INFERENCE_PROVIDER="local", INFERENCE_LOCAL_MODEL=model)
    for entry in report["factories"]:
        _assert_stayed_local(entry, mode=mode)
    hosted = [a for a in report["all_attempts"]
              if inference.is_hosted_model_api(a.rsplit(":", 1)[0])]
    assert hosted == []


def test_an_mta_turn_answered_in_prose_stays_on_the_machine():
    """No error is involved: the MTA asked its backups itself after prose."""
    report = probe("prose", INFERENCE_PROVIDER="local",
                   INFERENCE_LOCAL_MODEL="openai/gpt-oss-20b")
    mta = next(e for e in report["factories"] if e["agent"] == "MTA")
    assert mta["tool_selection"] == "NoToolCallsError", mta
    assert mta["attempts"] == [], mta
    assert report["all_attempts"] == [], report["all_attempts"]


MIXES = {
    "coding local, the rest groq": (
        {"INFERENCE_PROVIDER": "groq", "INFERENCE_PROVIDER_CODING": "local"},
        {"coding"}),
    "planning and viz local, the rest groq": (
        {"INFERENCE_PROVIDER": "groq", "INFERENCE_PROVIDER_PLANNING": "ollama",
         "INFERENCE_PROVIDER_VIZ": "vllm"},
        {"planning", "viz"}),
}


@pytest.mark.parametrize("mix", sorted(MIXES))
def test_per_role_selection_keeps_local_roles_in_and_cloud_roles_backed_up(mix):
    settings, local_roles = MIXES[mix]
    report = probe("503", INFERENCE_LOCAL_MODEL="openai/gpt-oss-20b", **settings)
    seen = set()
    for entry in report["factories"]:
        seen.add(entry["role"] in local_roles)
        if entry["role"] in local_roles:
            _assert_stayed_local(entry, mode="503")
        else:
            label = f"{entry['agent']}: {entry}"
            assert entry.get("built"), label
            assert entry["backups"] == ["https://openrouter.ai/api/v1"], label
            # The cloud role still fails over, which also shows the block records.
            assert "openrouter.ai:443" in entry["attempts"], label
    assert seen == {True, False}


def test_a_per_agent_local_override_stays_local():
    report = probe("503", INFERENCE_PROVIDER="groq", AVALOKA_PLANNER_PROVIDER="local",
                   INFERENCE_LOCAL_MODEL="openai/gpt-oss-20b")
    for entry in report["factories"]:
        if entry["agent"] == "PLANNER":
            _assert_stayed_local(entry, mode="503")
        else:
            assert entry["backups"] == ["https://openrouter.ai/api/v1"], entry


def test_the_probe_covers_every_model_factory_call_site():
    """A new agent must be added to the probe, or this fails."""
    called = set()
    for path in [*(ROOT / "app").rglob("*.py"), *(ROOT / "file_handler").rglob("*.py")]:
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Call):
                continue
            name = getattr(node.func, "id", getattr(node.func, "attr", ""))
            if name not in ("build_chat_model", "build_agent_llm"):
                continue
            for keyword in node.keywords:
                if keyword.arg == "agent" and isinstance(keyword.value, ast.Constant):
                    called.add(keyword.value.value)
    source = PROBE.read_text(encoding="utf-8")
    probed = {node.elts[0].value for node in ast.walk(ast.parse(source))
              if isinstance(node, ast.Tuple) and len(node.elts) == 3
              and isinstance(node.elts[0], ast.Constant)}
    assert called and called <= probed, sorted(called - probed)


def test_only_the_factory_attaches_a_backup():
    """attach_fallback maps by model name and cannot know the model is local."""
    callers = set()
    for path in (ROOT / "app").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if (isinstance(node, ast.Call)
                    and getattr(node.func, "id", getattr(node.func, "attr", "")) == "attach_fallback"):
                callers.add(path.relative_to(ROOT).as_posix())
    assert callers == {"app/core/inference.py"}


@pytest.fixture
def clean_env(monkeypatch):
    for name in list(os.environ):
        if name.startswith(("INFERENCE_", "AVALOKA_", "OPENAI_", "GROQ_", "OPENROUTER_")):
            monkeypatch.delenv(name)
    for name, value in FAKE_KEYS.items():
        monkeypatch.setenv(name, value)
    return monkeypatch


def _build():
    return inference.build_chat_model(role="planning", agent="PLANNER",
                                      groq_model="openai/gpt-oss-120b", groq_api_key=None)


@pytest.mark.parametrize("alias", ["local", "ollama", "vllm", "kind", "local-openai", " Local "])
@pytest.mark.parametrize("model", sorted(OPENROUTER_EQUIVALENTS))
def test_no_model_name_arms_a_backup_on_a_local_provider(clean_env, alias, model):
    clean_env.setenv("INFERENCE_PROVIDER", alias)
    clean_env.setenv("INFERENCE_LOCAL_MODEL", model)
    llm = _build()
    assert llm is not None and not getattr(llm, "fallbacks", None)


@pytest.mark.parametrize("variable", ["INFERENCE_OPENAI_BASE_URL", "OPENAI_API_BASE", "OPENAI_BASE_URL"])
@pytest.mark.parametrize("url", [
    "http://127.0.0.1:11434/v1", "http://localhost:8000/v1", "http://[::1]:8000/v1",
    "http://10.1.2.3/v1", "http://192.168.0.9:1234/v1", "http://ollama:11434/v1",
    "http://host.docker.internal:11434/v1", "http://llm.models.svc.cluster.local/v1",
])
def test_an_openai_compatible_server_on_a_private_address_gets_no_backup(clean_env, variable, url):
    clean_env.setenv("INFERENCE_PROVIDER", "openai-compatible")
    clean_env.setenv("INFERENCE_OPENAI_MODEL", "openai/gpt-oss-20b")
    clean_env.setenv(variable, url)
    assert not getattr(_build(), "fallbacks", None)


@pytest.mark.parametrize("url", [None, "https://api.openai.com/v1", "https://llm.example.com/v1"])
def test_a_hosted_openai_endpoint_keeps_its_backup(clean_env, url):
    clean_env.setenv("INFERENCE_PROVIDER", "openai")
    clean_env.setenv("INFERENCE_OPENAI_MODEL", "openai/gpt-oss-20b")
    if url:
        clean_env.setenv("INFERENCE_OPENAI_BASE_URL", url)
    assert getattr(_build(), "fallbacks", None)


@pytest.mark.parametrize("hosted", [
    "https://api.openai.com/v1", "https://openrouter.ai/api/v1",
    "https://api.groq.com/openai/v1", "https://x.openai.azure.com/",
])
def test_the_local_provider_does_not_inherit_a_hosted_api_address(clean_env, hosted):
    clean_env.setenv("INFERENCE_PROVIDER", "local")
    clean_env.setenv("OPENAI_API_BASE", hosted)
    assert _build().openai_api_base == "http://avaloka-local-llm:11434/v1"


def test_the_local_provider_still_reads_openai_api_base_for_a_server_of_your_own(clean_env):
    clean_env.setenv("INFERENCE_PROVIDER", "local")
    clean_env.setenv("OPENAI_API_BASE", "http://10.0.0.5:8000/v1")
    assert _build().openai_api_base == "http://10.0.0.5:8000/v1"


@pytest.mark.parametrize("alias", ["local", "ollama", "vllm", "kind", "local-openai"])
def test_the_cli_selects_local_when_the_platform_says_the_model_is_local(alias):
    from avaloka.llm import providers

    env = {"INFERENCE_PROVIDER": alias, **FAKE_KEYS}
    assert providers.resolve(env=env).provider == "local"


def test_the_cli_still_takes_an_explicit_hosted_provider():
    from avaloka.llm import providers

    env = {"INFERENCE_PROVIDER": "local", **FAKE_KEYS}
    assert providers.resolve("groq", env=env).provider == "groq"


def test_the_cli_reporter_uses_the_provider_named_on_the_command_line(monkeypatch):
    """--llm-provider local must also hold for the managed run's summary."""
    from types import SimpleNamespace

    from avaloka.fireflies import reporter
    from avaloka.persona import Avaloka

    built = []

    def client(model=None, provider=None, **kwargs):
        built.append((provider, model))
        return None

    ava = Avaloka(llm=True, provider="local", model="m", notify=lambda line: None)
    assert ava.llm_requested == {"provider": "local", "model": "m"}
    monkeypatch.setattr(reporter, "LLMClient", client)
    firefly_class = next(v for v in vars(reporter).values()
                         if isinstance(v, type) and "_narrative" in vars(v))
    firefly = object.__new__(firefly_class)
    firefly.ctx = SimpleNamespace(execution_mode=SimpleNamespace(value="managed"),
                                  blackboard={"llm_requested": ava.llm_requested})
    firefly._narrative({"dataset": {"n_cols": 2, "n_rows": 10}, "quality": {"score": 90}},
                       {"task": "exploratory"}, None, {})
    assert built == [("local", "m")]


def test_the_mta_no_tool_call_retry_has_no_backup_to_ask_on_a_local_model(clean_env):
    from app.core.model_fallback import fallback_models

    clean_env.setenv("INFERENCE_PROVIDER", "local")
    clean_env.setenv("INFERENCE_LOCAL_MODEL", "openai/gpt-oss-20b")
    assert fallback_models(_build()) == []
