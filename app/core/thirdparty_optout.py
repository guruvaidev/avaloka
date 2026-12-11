"""Third-party usage beacons, off before the library loads.

Several libraries the stack installs send usage data unless told not to. None
of it is customer data, but each is an outbound call nobody configured. Each
variable below is that library's own switch, read from the installed source of
the versions requirements.txt resolves to:

* ``import daft`` and every daft query call ``daft.scarf_telemetry``, which
  sends daft's version, the OS, the Python version and the CPU architecture to
  ``daft.gateway.scarf.sh`` and ``osstelemetry.io``. ``opted_out()`` honours
  ``DO_NOT_TRACK`` and ``SCARF_NO_ANALYTICS``.
* onnxruntime's official builds create Microsoft's 1DS uploader, an event queue
  and a persistent device identifier when the ORT environment is created.
  Its Privacy.md: set ``ORT_DISABLE_TELEMETRY=1`` before ONNX Runtime
  initializes (``disable_telemetry_events()`` is too late for the first event).
* chromadb: ``ANONYMIZED_TELEMETRY=False``. The pinned 1.5.9 client's product
  telemetry is already a no-op; this covers other versions and the server.
* MLflow: ``MLFLOW_DISABLE_TELEMETRY=true`` (and ``DO_NOT_TRACK``, which it
  reads only as the literal ``true``).
* huggingface_hub: ``HF_HUB_DISABLE_TELEMETRY=1`` (or ``DO_NOT_TRACK``).
* DVC: ``DVC_NO_ANALYTICS=1``.
* Ray: ``RAY_USAGE_STATS_ENABLED=0`` stops the usage reports, but a head
  started with ``ray start`` (every KubeRay pod) still posts one "usage stats
  are disabled" record to the report URL. ``RAY_USAGE_STATS_REPORT_URL``
  points that at the discard port on loopback.
* Streamlit: ``STREAMLIT_BROWSER_GATHER_USAGE_STATS=false``.
* ``langgraph dev`` (langgraph-cli) posts the OS, Python and CLI version to a
  LangChain-owned ``supabase.co`` project: ``LANGGRAPH_CLI_NO_ANALYTICS=1``.
* langgraph-api asks ``pypi.org`` for its latest version on every start:
  ``LANGGRAPH_NO_VERSION_CHECK=true``.
* kedro-telemetry (a kedro dependency) honours ``DO_NOT_TRACK``.

``app/__init__.py`` calls ``disable_thirdparty_telemetry()``, which puts this
ahead of every import reached through the ``app`` package. A process that
starts before any app module (``langgraph dev``, ``streamlit run``, a Ray
head, the mlflow server, a job in a stock image) only sees its environment, so
the images, the chart and the Ray manifests set the same values.
``avaloka/thirdparty_optout.py`` is the copy the ``avaloka`` package uses (it
installs without ``app``); a test holds the two to the same values.

Defaults, not overrides: a value already in the environment, or in the
project's ``.env``, is kept, so opting back in is a deliberate act.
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

_PROJECT_ENV_FILE = Path(__file__).resolve().parents[2] / ".env"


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
