"""The product replay cannot hide the suites after it.

It ran as a plain command ahead of them, so a crash in it (a native abort in
its child once did) ended the Run Tests step before the main, recipes and
LangGraph server suites ran. Its status is deferred like theirs and counted in
the verdict.
"""
from __future__ import annotations

import pathlib
import re

import pytest
import yaml

REPO = pathlib.Path(__file__).resolve().parents[2]
PIPELINES = REPO / "bitbucket-pipelines.yml"


def _script():
    if not PIPELINES.exists():
        manifest = (REPO / "oss/manifest.yaml").read_text()
        if re.search(rf"^\s*- path: {re.escape(PIPELINES.name)}\s*$", manifest, re.M):
            pytest.skip("the pipeline file is withheld from the public tree by oss/manifest.yaml")
        pytest.fail("the pipeline file is missing")
    steps = yaml.safe_load(PIPELINES.read_text())["definitions"]["steps"]
    step = next(s["step"] for s in steps if s["step"]["name"] == "Run Tests")
    return [l for l in step["script"] if isinstance(l, str)]


def test_the_replay_line_is_deferred_and_counted():
    script = _script()
    lines = [i for i, l in enumerate(script) if "test_product_replay.py" in l and "pytest" in l
             and "--ignore" not in l]
    assert len(lines) == 1, "Run Tests must have exactly one replay line"
    line = script[lines[0]]
    assert re.match(r"\s*rc=0;\s", line), line[:80]
    assert re.search(r'\|\|\s*rc=\$\?;\s*echo\s+"\$rc"\s*>\s*"\$REPLAY_SUITE_RC"\s*$', line), line[-120:]
    assert any(re.match(r"export REPLAY_SUITE_RC=\S+$", l.strip()) for l in script[:lines[0]])
    verdict = [i for i, l in enumerate(script) if 'cat "$REPLAY_SUITE_RC"' in l]
    assert len(verdict) == 1 and verdict[0] > lines[0]
    assert re.search(r'\[\s*"\$replay_rc"\s*=\s*0\s*\]\s*\|\|\s*failed=1', script[verdict[0]])
    assert script[verdict[0]].strip().splitlines()[-1].strip() == '[ "$failed" = 0 ]'


def test_the_replay_child_ends_without_interpreter_finalization():
    text = (REPO / "avaloka/benchmark/conversational_product.py").read_text()
    assert "def _exit_without_finalizing(code: int)" in text and "os._exit(code)" in text
    main_block = text[text.index('if __name__ == "__main__":'):]
    assert 'sys.argv[1] == "child"' in main_block and "_exit_without_finalizing(status)" in main_block


def test_the_exit_helper_flushes_then_exits(monkeypatch, capsys):
    from avaloka.benchmark import conversational_product as cp

    calls = []
    monkeypatch.setattr(cp.os, "_exit", lambda code: calls.append(code))
    print("results written")
    cp._exit_without_finalizing(3)
    assert calls == [3]
    assert "results written" in capsys.readouterr().out
