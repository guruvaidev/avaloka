"""The main suite is split across two CI steps, and nothing falls between them.

One step could no longer finish inside the pipeline's 120-minute limit, so the
main suite's test files are divided between "Run Tests" and "Run Tests (main
suite, shard 2 of 2)" (tests/conftest.py, AVALOKA_TEST_SHARD). A split can lose
tests without turning anything red -- a tier that runs only one half, or a
selector that drops a file from both -- so both are held here.
"""
from __future__ import annotations

import os
import pathlib
import re
import shlex
import subprocess
import sys

import pytest
import yaml

from tests.conftest import shard_of

REPO = pathlib.Path(__file__).resolve().parents[2]
PIPELINES = REPO / "bitbucket-pipelines.yml"
FIRST = "Run Tests"
SECOND = "Run Tests (main suite, shard 2 of 2)"


def _pipelines():
    # The generated public tree withholds the pipeline file.
    if not PIPELINES.exists():
        manifest = (REPO / "oss/manifest.yaml").read_text()
        if re.search(rf"^\s*- path: {re.escape(PIPELINES.name)}\s*$", manifest, re.M):
            pytest.skip("bitbucket-pipelines.yml is withheld from the public tree by oss/manifest.yaml")
        pytest.fail("bitbucket-pipelines.yml is missing")
    return yaml.safe_load(PIPELINES.read_text())


def _step_names(items):
    for item in items:
        if "step" in item:
            yield item["step"]["name"]
        elif "parallel" in item:
            par = item["parallel"]
            yield from _step_names(par["steps"] if isinstance(par, dict) else par)


def _main_command(step_name):
    """The step's main-suite pytest command as words, without deferral plumbing."""
    steps = _pipelines()["definitions"]["steps"]
    step = next(s["step"] for s in steps if s["step"]["name"] == step_name)
    lines = [l for l in step["script"]
             if "pytest" in l and "not integration" in l and re.search(r"\stests/\s*(\|\||;|$)", l)]
    assert len(lines) == 1, f"{step_name} has {len(lines)} main-suite lines"
    command = lines[0].removeprefix("rc=0; ").split("||")[0]
    return shlex.split(command)


def test_every_tier_that_runs_one_shard_runs_the_other():
    pipelines = _pipelines()["pipelines"]
    tiers = {f"branches/{k}": v for k, v in pipelines["branches"].items()}
    tiers.update({f"pull-requests/{k}": v for k, v in pipelines["pull-requests"].items()})
    gating = {name: list(_step_names(tier)) for name, tier in tiers.items()}
    running = [name for name, steps in gating.items() if FIRST in steps or SECOND in steps]
    assert "pull-requests/**" in running and any(n.startswith("branches/develop-") for n in running), running
    for name in running:
        assert (gating[name].count(FIRST), gating[name].count(SECOND)) == (1, 1), (
            f"{name} must run both shards once: {gating[name]}")


def test_the_two_steps_run_the_same_command_on_complementary_shards():
    first, second = _main_command(FIRST), _main_command(SECOND)
    shards = [[w for w in cmd if w.startswith("AVALOKA_TEST_SHARD=")] for cmd in (first, second)]
    assert shards == [["AVALOKA_TEST_SHARD=1/2"], ["AVALOKA_TEST_SHARD=2/2"]], shards
    rest = [[w for w in cmd if not w.startswith("AVALOKA_TEST_SHARD=")] for cmd in (first, second)]
    assert rest[0] == rest[1]


def test_every_test_file_belongs_to_exactly_one_shard_and_neither_is_empty():
    files = [p.relative_to(REPO).as_posix() for p in (REPO / "tests").rglob("test_*.py")]
    assert len(files) > 100, "found too few test files; the search is broken"
    by_shard = {1: 0, 2: 0}
    for rel in files:
        by_shard[shard_of(rel, 2)] += 1
    assert sum(by_shard.values()) == len(files) and min(by_shard.values()) > len(files) // 4, by_shard


def _collect(shard):
    env = {k: v for k, v in os.environ.items() if k != "AVALOKA_TEST_SHARD"}
    if shard:
        env["AVALOKA_TEST_SHARD"] = shard
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests/contract"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert run.returncode == 0, run.stdout[-2000:] + run.stderr[-2000:]
    return {line for line in run.stdout.splitlines() if "::" in line}


def test_a_real_collection_split_in_two_adds_up_to_the_whole():
    whole, first, second = _collect(None), _collect("1/2"), _collect("2/2")
    assert first and second, "a shard collected nothing"
    assert not first & second, sorted(first & second)[:5]
    assert first | second == whole, sorted(whole - (first | second))[:5]


@pytest.mark.parametrize("spec", ["3/2", "0/2", "half", "1"])
def test_a_malformed_shard_stops_the_run(spec):
    env = dict(os.environ, AVALOKA_TEST_SHARD=spec)
    run = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q", "-p", "no:cacheprovider", "tests/contract"],
        cwd=REPO, env=env, capture_output=True, text=True, timeout=300)
    assert run.returncode != 0 and "AVALOKA_TEST_SHARD" in run.stdout + run.stderr
