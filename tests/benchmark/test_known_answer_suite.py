"""The suite as a whole: it can fail, it is hermetic, and it plugs into the benchmark CLI."""

from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from avaloka.benchmark import suite
from avaloka.benchmark.known_answer import CASES, CASE_INDEX, select
from avaloka.benchmark.known_answer import oracles as o
from avaloka.benchmark.known_answer.cases import with_oracle
from avaloka.benchmark.known_answer.fake_model import FakeAnswerFn
from avaloka.benchmark.known_answer.report import as_dict, summarise
from avaloka.benchmark.known_answer.runner import (CORRECT_STABLE, STABLE_WRONG, run_case,
                                                   run_suite)
from avaloka.benchmark.known_answer.scorecard import known_answer_results
from avaloka.benchmark.known_defects import gate

REPO = Path(__file__).resolve().parents[2]

PROVIDER_KEYS = ("GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                 "OPENAI_API_KEY", "TOGETHER_API_KEY", "AZURE_API_KEY")


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in PROVIDER_KEYS:
        monkeypatch.delenv(k, raising=False)


# ---- the suite can fail -------------------------------------------------------
def test_a_deliberately_wrong_oracle_makes_the_correct_answer_grade_wrong(tmp_path):
    """D03 with ddof=0 as the oracle: the right answer (ddof=1) must now be WRONG."""
    wrong = with_oracle(CASE_INDEX["D03"], lambda f: float(f["data"].x.std(ddof=0)))
    fake = FakeAnswerFn("correct")                  # answers from the TRUE case table
    out = run_case(wrong, fake, 5, tmp_path)
    assert out.cls == STABLE_WRONG and out.n_correct == 0


def test_u08_with_the_wrong_column_as_oracle_rejects_the_right_answer(tmp_path):
    """The near-name case's truth is the mean of revenue_usd; an oracle that takes another column fails it,
    and a run that refuses (the old U05 behaviour) is graded wrong against the true one."""
    wrong = with_oracle(CASE_INDEX["U08"], lambda f: float(f["data"].revenue_usd.median()))
    assert run_case(wrong, FakeAnswerFn("correct"), 3, tmp_path / "a").n_correct == 0
    from avaloka.benchmark.known_answer.answer import parse_answer
    from avaloka.benchmark.known_answer.grading import grade
    g = grade(CASE_INDEX["U08"], parse_answer('ANSWER: {"value": null, "flags": ["column_not_found"], "refused": true}'))
    assert not g.correct and not g.answered


def test_c02_with_the_naive_difference_as_oracle_rejects_the_adjusted_answer(tmp_path):
    naive = with_oracle(CASE_INDEX["C02"], lambda f: {
        "est": float(f["data"][f["data"].t == 1].y.mean() - f["data"][f["data"].t == 0].y.mean()),
        "lo": float(f["data"][f["data"].t == 1].y.mean() - f["data"][f["data"].t == 0].y.mean()) - 0.05,
        "hi": float(f["data"][f["data"].t == 1].y.mean() - f["data"][f["data"].t == 0].y.mean()) + 0.05})
    out = run_case(naive, FakeAnswerFn("correct"), 3, tmp_path)
    assert out.n_correct == 0


def test_a_planted_wrong_constant_fails_exactly_that_case_and_the_run_exits_nonzero():
    fake = FakeAnswerFn({"G04": "wrong_stable"}, default="correct")
    results, outcomes = known_answer_results(fake, 3)
    failed = [r.task for r in results if not r.passed]
    assert failed == ["known_answer:G04"]
    verdict = gate(results)
    assert verdict.new_failures and not verdict.ok          # the exit code would be 1


def test_all_correct_run_passes_and_the_gate_is_clean():
    results, _ = known_answer_results(FakeAnswerFn("correct"), 2)
    assert len(results) == 39 and all(r.passed for r in results) and gate(results).ok


def test_jitter_inside_tolerance_is_correct_but_fails_the_identity_check():
    results, outcomes = known_answer_results(FakeAnswerFn("jitter"), 6, select(["D01"]))
    (r,) = results
    names = {c.name: c.passed for c in r.checks}
    assert names == {"answers_correct_in_every_run": True, "answer_identical_across_runs": False}
    assert not r.passed


def test_the_oracle_edit_is_what_changed_not_the_data(tmp_path):
    # same case, same frames, same fake: only the oracle differs
    base = run_case(CASE_INDEX["D03"], FakeAnswerFn("correct"), 2, tmp_path / "a")
    wrong = run_case(with_oracle(CASE_INDEX["D03"], lambda f: float(f["data"].x.std(ddof=0))),
                     FakeAnswerFn("correct"), 2, tmp_path / "b")
    assert base.cls == CORRECT_STABLE and wrong.cls == STABLE_WRONG


# ---- hermetic ----------------------------------------------------------------
def test_the_default_run_touches_no_network_and_needs_no_key(monkeypatch):
    attempts = []

    def deny(*a, **k):
        attempts.append(a)
        raise AssertionError("network used by the hermetic suite")
    monkeypatch.setattr(socket.socket, "connect", deny)
    monkeypatch.setattr(socket, "create_connection", deny)
    assert all(k not in os.environ for k in PROVIDER_KEYS)
    run_suite(FakeAnswerFn("correct"), 2)
    assert attempts == []


def test_cases_write_only_under_the_generated_directory(tmp_path, monkeypatch):
    written = []
    real = pd.DataFrame.to_csv

    def spy(self, path_or_buf=None, *a, **k):
        written.append(str(path_or_buf))
        return real(self, path_or_buf, *a, **k)
    monkeypatch.setattr(pd.DataFrame, "to_csv", spy)
    run_suite(FakeAnswerFn("correct"), 1, workdir=tmp_path)
    assert written and all(Path(p).resolve().is_relative_to(tmp_path.resolve()) for p in written)


def test_no_case_module_reads_a_file():
    # the generators and oracles are pure functions of a seed
    for name in ("datasets.py", "oracles.py", "cases.py"):
        src = (REPO / "avaloka/benchmark/known_answer" / name).read_text()
        for needle in ("read_csv", "open(", "read_parquet", "requests", "urllib", "socket"):
            assert needle not in src, f"{name} mentions {needle}"


def test_oracles_import_no_avaloka():
    src = (REPO / "avaloka/benchmark/known_answer/oracles.py").read_text()
    assert "import avaloka" not in src and "from avaloka" not in src


def test_data_is_deterministic_per_case():
    for case in CASES:
        a, b = case.frames(), case.frames()
        for name in a:
            pd.testing.assert_frame_equal(a[name], b[name])


def test_no_case_carries_customer_data_or_a_row_count_over_a_thousand():
    for case in CASES:
        assert all(len(f) <= 1000 for f in case.frames().values()), case.id


# ---- registration and the CLI -----------------------------------------------
def test_family_is_registered_but_not_in_the_default_scorecard():
    ka = suite.known_answer_tasks()
    assert len(ka) == 39 and {t.family for t in ka} == {"known_answer"}
    default = suite.all_tasks()
    assert not any(t.family == "known_answer" for t in default)
    assert len(suite.all_tasks(include_known_answer=True)) == len(default) + 39


def test_the_task_builder_writes_a_readable_table(tmp_path):
    t = suite.known_answer_tasks()[0]
    path = t.dataset.builder(tmp_path / "d.csv")
    assert len(pd.read_csv(path)) == 200


def _cli(*args, env=None):
    e = {k: v for k, v in os.environ.items() if k not in PROVIDER_KEYS}
    e["MLFLOW_DISABLE_AGENT_HINT"] = "1"
    e.update(env or {})
    return subprocess.run([sys.executable, "-m", "avaloka.benchmark", "run", "--family",
                           "known_answer", "--quiet", *args], capture_output=True, text=True,
                          cwd=REPO, env=e, timeout=300)


def test_cli_hermetic_run_exits_zero_and_writes_provenance(tmp_path):
    out = tmp_path / "card.json"
    r = _cli("--runs", "2", "--json", str(out))
    assert r.returncode == 0, r.stdout[-800:] + r.stderr[-800:]
    doc = json.loads(out.read_text())
    ka = doc["known_answer"]
    assert ka["live"] is False and ka["adapter"] == "fake" and ka["n_runs_per_case"] == 2
    assert ka["model_id"] == "fake:correct" and len(ka["data_seeds"]) == 39
    assert "commit" in ka and ka["summary"]["classes"]["correct-stable"] == 39
    assert doc["by_family"] == {"known_answer": 1.0}


def test_cli_exits_one_when_the_fake_is_scripted_wrong():
    assert _cli("--runs", "2", "--fake", "wrong_stable", "--case", "D03").returncode == 1


def test_cli_refuses_a_live_adapter_without_live():
    r = _cli("--adapter", "model", "--model", "ollama/x")
    assert r.returncode == 2 and "--live" in r.stderr


def test_cli_refuses_anthropic_as_the_model(tmp_path):
    r = _cli("--adapter", "model", "--model", "anthropic/claude", "--live")
    assert r.returncode != 0


# ---- the summary is recomputed -----------------------------------------------
def test_json_summary_matches_the_per_run_records():
    outcomes = run_suite(FakeAnswerFn({"D03": "wrong_stable", "U03": "no_flag", "D01": "jitter"}), 4)
    doc = as_dict(outcomes, adapter="fake", model_id="fake", n_runs=4, temperature=None, live=False)
    runs = [r for c in doc["cases"] for r in c["runs"] if r["error"] is None]
    assert doc["summary"]["accuracy"] == pytest.approx(
        sum(1 for r in runs if r["correct"]) / len(runs), abs=1e-4)
    assert doc["summary"]["stable_wrong"] == ["D03", "U03"]
    assert doc["summary"] == summarise(outcomes)


# ---- the real analysis path (deterministic, no model) -------------------------
def test_analyze_adapter_goes_through_run_analyze_and_is_graded(tmp_path):
    from avaloka.benchmark.known_answer.adapters import AnalyzeMissionAnswerFn
    out = run_suite(AnalyzeMissionAnswerFn(), 1, select(["D01", "J01"]), workdir=tmp_path)
    d01, j01 = out
    assert d01.cls == CORRECT_STABLE, [r.grade.reason for r in d01.runs]   # the product answers a mean exactly
    # a two-table join is outside what one analyze mission reads: unanswered, graded wrong, not errored
    assert j01.runs[0].grade is not None and not j01.runs[0].grade.answered and not j01.runs[0].grade.correct
