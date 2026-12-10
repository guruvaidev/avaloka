"""Which model ids understand gpt-oss style ``reasoning_effort``.

One place, so the factory (``inference``), the planner and the fallback chain
(``model_fallback``) cannot disagree. The hosted ids carry the vendor
(``openai/gpt-oss-120b``); the local Ollama tag does not (``gpt-oss:20b``), and
the bare spelling used to miss the match, so a locally served gpt-oss never got
an effort and thought at the server's medium default.

Other models (Granite, Gemma, deepseek-r1) use different reasoning controls or
none, and would reject or ignore these values: they must not match.
"""
from __future__ import annotations

REASONING_MODEL_PREFIXES = ("openai/gpt-oss", "gpt-oss")


def supports_reasoning(model: str) -> bool:
    """True when *model* accepts gpt-oss style reasoning kwargs."""
    return (model or "").lower().startswith(REASONING_MODEL_PREFIXES)
