"""Third-party usage beacons off for the ``avaloka`` CLI and library.

The same switches and the same code as ``app/core/thirdparty_optout.py``,
which says what each one silences. This copy exists because ``avaloka``
installs without the ``app`` package; tests/test_thirdparty_optout.py holds
the two to the same values.

Defaults, not overrides: a value already in the environment, or in ``.env``
at the root of a source checkout, is kept.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Dict

#: Where Ray's "usage stats are disabled" record goes instead of usage-stats.ray.io.
RAY_REPORT_URL_VAR = "RAY_USAGE_STATS_REPORT_URL"

#: Every variable here, set to this value, disables a third-party usage beacon.
THIRDPARTY_TELEMETRY_OPTOUT_ENV: Dict[str, str] = {
    "DO_NOT_TRACK": "true",                          # daft; also mlflow, HF hub, kedro
    "SCARF_NO_ANALYTICS": "true",                    # daft's Scarf gateway
    "ORT_DISABLE_TELEMETRY": "1",                    # onnxruntime 1DS
    "ANONYMIZED_TELEMETRY": "False",                 # chromadb
    "MLFLOW_DISABLE_TELEMETRY": "true",              # mlflow
    "HF_HUB_DISABLE_TELEMETRY": "1",                 # huggingface_hub
    "DVC_NO_ANALYTICS": "1",                         # dvc
    "RAY_USAGE_STATS_ENABLED": "0",                  # Ray usage reports
    RAY_REPORT_URL_VAR: "http://127.0.0.1:9/",       # Ray's "disabled" record
    "STREAMLIT_BROWSER_GATHER_USAGE_STATS": "false", # streamlit
    "LANGGRAPH_CLI_NO_ANALYTICS": "1",               # `langgraph dev`
    "LANGGRAPH_NO_VERSION_CHECK": "true",            # langgraph-api -> pypi.org
}

_PROJECT_ENV_FILE = Path(__file__).resolve().parents[1] / ".env"


def _from_env_file() -> Dict[str, str]:
    """Switches the project's ``.env`` sets. ``load_dotenv()`` runs later and
    never replaces a variable already set, so a default written first would
    silently beat the user's own line."""
    try:
        from dotenv import dotenv_values

        values = dotenv_values(os.environ.get("AVALOKA_ENV_FILE") or _PROJECT_ENV_FILE)
    except Exception:  # no python-dotenv, or an unreadable file: defaults stand
        return {}
    return {k: v for k, v in values.items() if k in THIRDPARTY_TELEMETRY_OPTOUT_ENV and v}


def disable_thirdparty_telemetry() -> Dict[str, str]:
    """Default the opt-out variables in this process; returns them as now set.

    Idempotent and cheap. A child process inherits them from ``os.environ``.
    The returned map carries the user's own value wherever there is one, so
    passing it on (a Ray runtime_env, a pod spec) propagates an opt-in rather
    than overriding it.
    """
    user = _from_env_file()
    for name, value in THIRDPARTY_TELEMETRY_OPTOUT_ENV.items():
        # Someone who turned Ray's reports on gets Ray's own report URL.
        if name == RAY_REPORT_URL_VAR and os.environ.get("RAY_USAGE_STATS_ENABLED") == "1":
            continue
        os.environ.setdefault(name, user.get(name, value))
    return {n: os.environ[n] for n in THIRDPARTY_TELEMETRY_OPTOUT_ENV if n in os.environ}
