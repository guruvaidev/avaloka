# conftest.py
import os

# ---------------------------------------------------------------------------
# Windows hard-crash guard (0xC0000005) -- MUST run before any app import.
#
# retrieve_memory abandons its worker thread after a 3s circuit breaker. The
# orphan then calls into ChromaDB's Rust bindings while the graph has already
# moved on, and on Windows that takes the whole interpreter down with an access
# violation partway through a run. The symptom is brutal to diagnose: pytest
# prints a dot or two and returns to the prompt with exit code -1073741819 and
# no summary, so it reads as "the tests won't run" rather than as a crash.
# Neither `-p no:faulthandler` nor `2> nul` helps -- those hide the reporting,
# not the death.
#
# Pointing Layer 2 at a dead port forces it onto its supported in-process
# fallback, which never reaches the Rust bindings. setdefault so an explicit
# CHROMA_HOST/CHROMA_PORT from the environment still wins.
#
# conftest.py is imported before any test module, which is what makes this the
# right place: setting it in the shell works too, but has to be redone in every
# new terminal and is undiscoverable when forgotten.
# Remove once the orphaned-thread teardown is fixed.
# ---------------------------------------------------------------------------
os.environ.setdefault("CHROMA_HOST", "127.0.0.1")
os.environ.setdefault("CHROMA_PORT", "59999")

# ---------------------------------------------------------------------------
# Lineage goes to a throwaway file -- MUST run before any app import.
#
# Every test that runs an execution node, a training node or the preparation
# pipeline reaches app/agents/lineage_hooks.py, and the store resolves its
# location from AVALOKA_LINEAGE_DB_URL, then POSTGRES_URL. A developer with
# POSTGRES_URL exported, or a CI job that provides one, would have the suite
# write test datasets into a real shared database.
#
# Assigned, not setdefault: whatever the environment says, the suite does not
# write there. Tests that want a real Postgres name it themselves through
# AVALOKA_TEST_POSTGRES_URL (tests/test_lineage.py).
# ---------------------------------------------------------------------------
import tempfile

_LINEAGE_TEST_DIR = tempfile.mkdtemp(prefix="avaloka-lineage-tests-")
os.environ["AVALOKA_LINEAGE_DB_URL"] = "sqlite:///" + os.path.join(
    _LINEAGE_TEST_DIR, "lineage.db").replace(os.sep, "/")
os.environ.pop("AVALOKA_LINEAGE", None)

# ---------------------------------------------------------------------------
# A deployment key for sealed credentials -- MUST run before any app import.
#
# Customer database credentials are sealed at rest and in transit under
# DB_ENCRYPTION_KEY (app/mcp_server/credentials.py); a registration with no
# key is refused. A real deployment always has one; so does the suite: a fresh
# random value per run, never a published one. setdefault so a key from the
# environment still wins. Tests about a missing or published key set their own.
# ---------------------------------------------------------------------------
import secrets as _secrets

os.environ.setdefault("DB_ENCRYPTION_KEY", "pytest-" + _secrets.token_hex(32))
# Services provision generated secrets into the .env file at startup
# (app/core/provisioning.py). The suite never writes the repository's .env.
os.environ["AVALOKA_ENV_FILE"] = os.path.join(_LINEAGE_TEST_DIR, "avaloka-test.env")

# ---------------------------------------------------------------------------
# Third-party usage beacons off for the whole test session, including a test
# that imports daft or mlflow before anything under app/.
# ---------------------------------------------------------------------------
import app  # noqa: E402,F401  (app/__init__.py sets the switches)

import pytest


def pytest_configure(config):
    config.addinivalue_line("markers", "cloud: mark test as requiring real cloud credentials")


# ---------------------------------------------------------------------------
# Collection-time marking
# ---------------------------------------------------------------------------
# pytest.ini has declared `integration` ("exercises real agents/LLMs") since
# before the open-source release, and almost nothing ever carried it. So the
# hermetic CI stage -- which selects `not integration` precisely to stay
# runnable without Redis, a server or cloud credentials -- pulled in the whole
# end-to-end suite anyway and failed 378 tests on a clean checkout.
#
# The tests are not wrong and the marker expression is not wrong; the marker was
# simply never applied. Applying it by location is deliberate: a per-file
# decision drifts the moment someone adds a file, whereas "everything under
# tests/e2e/ is end-to-end" is a rule that keeps being true. Anything needing a
# service also needs the marker, and a file can still opt in by hand.
#
# Nothing is deleted and nothing is skipped by default. `pytest` with no -m
# still runs all of it; only the hermetic selection filters these out.

# ---------------------------------------------------------------------------
# Files named test_*.py that are not tests
# ---------------------------------------------------------------------------
# These two are operator diagnostics: an argparse __main__, a required CSV path
# supplied by the person running them, a real LLM call, and a printed report to
# read. They contain no assertions and cannot pass as tests -- pytest collects
# them only because of the filename, then errors with "fixture 'csv_path' not
# found" on every run.
#
# Ignored rather than renamed: their own usage lines, and the docs, say
# `python tests/test_new_sampler_standalone.py --csv-path ...`, and that still
# works. Ignoring them at collection also skips their module-level daft import,
# which is not free.
collect_ignore = [
    "test_new_sampler_standalone.py",
    "test_profiling_agent_standalone.py",
]


# Both rules are anchored at tests/. They used to be a bare substring and a bare
# suffix -- "tests/e2e/" anywhere in the path, "_integration.py" at the end of
# any path -- which is broader than "these suites" and would have silently
# deselected a test collected from anywhere else that happened to match, e.g.
# a vendored package's own tests/e2e/, or a module beside
# app/agents/mta/mlflow_integration.py. Nothing matched that way when this was
# tightened (the deselected count did not move), so this closes a hole rather
# than fixing a miscount; tests/test_integration_marker_scope.py pins it.
#
# A name ending _integration.py is a claim that the file needs something outside
# the process. Twelve files made that claim while mocking every boundary, and
# the gate believed the name and never ran them. They are now *_unit.py. The
# converse also happened: tests that looked mocked still shelled out to scp and
# kubectl or read a gs:// object. Before naming a file either way, run it with
# the network off and read what it touches.
#
# tests/e2e/ is NOT in the list. Its own harness runs every leg in-process over
# fakes by default (tests/e2e/conftest.py, "safe as a PR gate"); the legs that
# need a deployment skip via requires_deployed(), and the files that need cloud
# data or a model provider say so with a module marker (test_e3_real_dataset_gcs
# is `cloud`, test_e5_golden_missions is `integration`). Marking the whole
# directory took 500+ hermetic tests out of every gate from 2026-09-24, and the
# pack rotted unseen. Verified with the container network off before removal.
_TESTS_ROOT = "tests/"
_INTEGRATION_DIRS = ("tests/k8s/", "tests/infra/", "tests/containers/")
_INTEGRATION_SUFFIXES = ("_integration.py",)


@pytest.fixture(autouse=True)
def _no_live_ray_env(monkeypatch):
    """Tests must not inherit the developer's Ray cluster address. With
    RAY_DASHBOARD_URL set, ray_job_runner switches to DIRECT mode and builds a
    real JobSubmissionClient instead of the mocked kubectl path. A test that
    needs DIRECT mode sets the variable itself."""
    for var in ("RAY_DASHBOARD_URL", "RAY_API_SERVER_ADDRESS", "RAY_ADDRESS"):
        monkeypatch.delenv(var, raising=False)


@pytest.fixture(autouse=True)
def _no_registry_lookups(monkeypatch):
    """The image-exists preflight (app/core/image_check.py) asks a registry over the
    network. No test may do that unless it hands the check a fake transport."""
    monkeypatch.setenv("RAY_IMAGE_PREFLIGHT", "0")


def _wants_integration_marker(relpath: str) -> bool:
    normalised = relpath.replace("\\", "/")
    if not normalised.startswith(_TESTS_ROOT):
        return False
    if normalised.startswith(_INTEGRATION_DIRS):
        return True
    return normalised.endswith(_INTEGRATION_SUFFIXES)


def pytest_collection_modifyitems(config, items):
    """Mark end-to-end and integration suites so `-m 'not integration'` means it."""
    import pathlib
    root = pathlib.Path(str(config.rootpath))
    for item in items:
        try:
            rel = pathlib.Path(str(item.fspath)).relative_to(root).as_posix()
        except ValueError:
            continue
        if _wants_integration_marker(rel) and not any(
            m.name == "integration" for m in item.iter_markers()
        ):
            item.add_marker(pytest.mark.integration)
