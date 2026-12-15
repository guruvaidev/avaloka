"""Copying .env.example must not switch on tracing.

The LangGraph server traces for any non-empty LANGSMITH_API_KEY, a placeholder
included, and the install guide says to copy this file to .env. A placeholder
there once sent each run's input to api.smith.langchain.com.
"""
from __future__ import annotations

import pathlib

from dotenv import dotenv_values

REPO_ROOT = pathlib.Path(__file__).resolve().parents[1]


def test_env_example_does_not_turn_langsmith_tracing_on():
    values = dotenv_values(REPO_ROOT / ".env.example")
    assert values.get("LANGSMITH_API_KEY") == ""
    assert "LANGSMITH_TRACING" not in values
