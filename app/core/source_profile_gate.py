"""Whether a measured source profile may go into a prompt of the running app.

The planner path carries names, types and sample sizes only, never values: session
messages are persisted and a session can later be switched to a hosted provider. Even
that is added only when every agent's model is one the operator runs, because the
session's messages are read by every agent. With a hosted provider anywhere, nothing is
added: the prompt is what it was before.
"""

from __future__ import annotations

import os
import re

_PROVIDER_ENV = re.compile(r"^(INFERENCE_PROVIDER(_[A-Z]+)?|AVALOKA_(\w+)_PROVIDER)$")


def every_model_is_local() -> bool:
    """True only when every agent, role and override resolves to a local endpoint.

    Fails closed: if it cannot be decided, the answer is no.
    """
    try:
        from app.core import inference, model_config

        agents = set(model_config.DEFAULT_MODELS)
        agents.update(m.group(3).lower() for m in map(_PROVIDER_ENV.match, os.environ)
                      if m and m.group(3))
        roles = {a: model_config._AGENT_ROLE.get(a, "") for a in agents}
        providers = {inference.resolve_provider(role=roles[a], agent=a.upper()) for a in agents}
        providers.update(inference.resolve_provider(role=r, agent="UNSET")
                         for r in set(model_config._AGENT_ROLE.values()) | {""})
        return all(inference.serves_locally(p) for p in providers)
    except Exception:
        return False
