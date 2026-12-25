#!/usr/bin/env bash
# Run the tests that start a real `langgraph dev` (marker: langgraph_server), in a
# venv of their own that has the LangGraph CLI.
#
# Why a separate venv: langgraph-cli[inmem] brings langgraph-api 0.5.x, which caps
# cryptography <45. The main test environment installs requirements.txt only, so
# it runs the API's tests on the cryptography the API image ships (50.x). This
# venv layers requirements-langgraph-server.txt on top of it (--system-site-packages):
# only the CLI stack and the cryptography it needs land in the venv, and the
# main environment is not touched.
#
# Used by scripts/ci.sh (stage "langgraph server") and bitbucket-pipelines.yml
# (&test). tests/contract/test_c1_langgraph_server_venv.py keeps that wiring.
#
# Env: PYTHON (main interpreter, default python3), LANGGRAPH_SERVER_VENV
# (default .venv-langgraph-server), LANGGRAPH_SERVER_INSTALL_TIMEOUT (seconds,
# default 900). Extra arguments go to pytest.
set -euo pipefail
cd "$(dirname "$0")/.."
PY="${PYTHON:-python3}"
VENV="${LANGGRAPH_SERVER_VENV:-.venv-langgraph-server}"
MARKERS="langgraph_server and not cluster and not cloud and not integration"

[ -x "$VENV/bin/python" ] || "$PY" -m venv --system-site-packages "$VENV"
# The install is bounded and not silent. A silent, unbounded install once stalled
# in CI until the whole step hit its limit, with nothing in the log to say where.
LIMIT="${LANGGRAPH_SERVER_INSTALL_TIMEOUT:-900}"
bounded() {
    if command -v timeout >/dev/null 2>&1; then
        timeout --kill-after=30 "$LIMIT" "$@"
    else
        "$@"
    fi
}
echo "[langgraph-server] installing requirements-langgraph-server.txt (limit ${LIMIT}s)"
rc=0
if command -v uv >/dev/null 2>&1; then
    bounded uv pip install --python "$VENV/bin/python" -r requirements-langgraph-server.txt || rc=$?
else
    bounded "$VENV/bin/python" -m pip install --disable-pip-version-check --prefer-binary \
        --timeout 60 -r requirements-langgraph-server.txt || rc=$?
fi
if [ "$rc" -ne 0 ]; then
    echo "[langgraph-server] install failed with status $rc (124 or 137: it passed the ${LIMIT}s limit)" >&2
    exit "$rc"
fi
ver() { "$1" -c 'import importlib.metadata as m; print(m.version("cryptography"))'; }
echo "[langgraph-server] main env cryptography $(ver "$PY"); server venv cryptography $(ver "$VENV/bin/python")"
# CI=true is what makes these tests fail rather than skip if the CLI is missing.
exec "$VENV/bin/python" -m pytest -q -p no:cacheprovider -m "$MARKERS" "$@" tests/
