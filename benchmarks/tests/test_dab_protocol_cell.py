"""One cell end to end: the real harness, a fake DAB checkout, a fake agent, no network, no spend."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import date
from pathlib import Path

import pytest

from benchmarks.dab_protocol import budget as B
from benchmarks.dab_protocol import cell as CELL
from benchmarks.dab_protocol import ledger as L
from benchmarks.dab_protocol import sandbox as SB
from benchmarks.dab_protocol.protocol import Labels
from benchmarks.tests.dab_fakes import make_fake_dab, write_fake_agent

REPO = Path(__file__).resolve().parents[2]
TODAY = date(2026, 12, 6)
needs_seatbelt = pytest.mark.skipif(SB.sandbox_kind() != "seatbelt", reason="Seatbelt sandbox is macOS only")
TASKS = ["dab:agnews:1", "dab:agnews:2", "dab:bookreview:1", "dab:yelp:1"]


class Env:
    """A working directory with a fake DAB checkout, a budget, a ledger and a fake agent."""

    def __init__(self, tmp: Path, balance=None):
        self.tmp = tmp
        self.dab = make_fake_dab(tmp / "dab")
        self.agent = write_fake_agent(tmp / "fake_agent.py")
        self.budget = B.Budget(tmp / "work" / "budget.json", today=TODAY,
                               balance_fetcher=balance or (lambda: B.OpenRouterBalance(40.0, 40.0, "live")))
        self.budget.init()
        self.ledger = L.RunLedger(tmp / "work" / "ledger.jsonl")
        self.rates = tmp / "rates.json"
        self.rates.write_text(json.dumps({"groq": {"openai/gpt-oss-120b": {
            "input_usd_per_mtok": 0.33, "output_usd_per_mtok": 0.71, "cached_input_usd_per_mtok": 0.17,
            "checked_at": "2026-12-03"}}}))
        self.state = tmp / "state"
        self.runs = []

    def env(self, mode="correct", **extra):
        return {"PATH": os.environ["PATH"], "HOME": str(self.tmp), "TMPDIR": str(self.tmp),
                "AVALOKA_DAB_FAKE_MODE": mode, "AVALOKA_DAB_FAKE_STATE": str(self.state),
                "AVALOKA_DAB_INPUT_USD_PER_MTOK": "0.33", "AVALOKA_DAB_OUTPUT_USD_PER_MTOK": "0.71",
                "GROQ_API_KEY": "gsk-test-not-real", "GITHUB_ACCESS_TOKEN": "gh-test-not-real", **extra}

    def spec(self, cell_id="c1", model="ollama/fake", hints=False, tuned=False, tasks=TASKS, trials=2, **kw):
        return CELL.CellSpec(cell_id=cell_id, model=model, labels=Labels(hints, tuned), dab_root=self.dab,
                             out_dir=self.tmp / "work" / cell_id, real_agent_cmd=self.agent, trials=trials,
                             task_ids=tasks, isolation=kw.pop("isolation", "none-for-test"), **kw)

    def run(self, spec, mode="correct", runner=None, **envx):
        return CELL.run_cell(spec, budget=self.budget, ledger=self.ledger, env=self.env(mode, **envx),
                             rates_file=self.rates, repo_root=REPO, runner=runner)


@pytest.fixture
def e(tmp_path):
    return Env(tmp_path)


def kinds(e):
    return [x["kind"] for x in e.ledger.entries()]


# ------------------------------------------------------------------ a clean run
def test_a_cell_runs_the_real_harness_and_keeps_answer_and_trace_together(e):
    res = e.run(e.spec())
    assert res.status == "completed", res.reason
    assert res.score.pass_at_1 == pytest.approx(1.0) and res.score.n_trials_present == 8
    attempt = e.tmp / "work" / "c1" / "attempt-1"
    traces = sorted(p.name for p in (attempt / "traces").iterdir())
    assert len(traces) == 8 and traces[0].startswith("agnews_query1_run0")
    for t in (attempt / "traces").iterdir():
        assert (t / "tool_calls.jsonl").is_file() and (t / "model_calls.jsonl").is_file()
    rec = json.loads((attempt / "cell.json").read_text())
    assert all(t["traced"] for t in rec["trials"])
    # the harness record points at the retained copy, not the scratch directory
    harness = json.loads((attempt / "harness" / "dab.json").read_text())
    log = harness["results"]["dab_avaloka_native"]["tasks"]["dab:agnews:1"]["trials"][0]["outcome"]["artifacts"]["tool_log"]
    assert str(attempt / "traces") in log


def test_the_agent_gets_the_hints_flag_the_operator_labelled_not_a_default(e):
    res = e.run(e.spec(hints=True))
    harness = json.loads((e.tmp / "work" / "c1" / "attempt-1" / "harness" / "dab.json").read_text())
    task = harness["results"]["dab_avaloka_native"]["tasks"]["dab:agnews:1"]["trials"][0]
    saw = [ev for ev in task["outcome"]["trajectory"] if ev["kind"] == "fake_saw"]
    assert saw == [{"kind": "fake_saw", "hints": True}]               # the hint text reached the agent
    assert res.score.labels.hints_used is True
    assert res.report["score"]["labels"] == {"hints_used": "yes", "tuned_prompt": "no"}
    off = e.run(e.spec(cell_id="c2", hints=False))
    h2 = json.loads((e.tmp / "work" / "c2" / "attempt-1" / "harness" / "dab.json").read_text())
    t2 = h2["results"]["dab_avaloka_native"]["tasks"]["dab:agnews:1"]["trials"][0]
    assert [ev for ev in t2["outcome"]["trajectory"] if ev["kind"] == "fake_saw"] == [{"kind": "fake_saw", "hints": False}]


def test_every_attempt_trial_and_spend_is_in_the_ledger(e):
    e.run(e.spec())
    k = kinds(e)
    assert k[0] == "cell_requested" and "attempt_started" in k and "attempt_finished" in k
    assert k.count("trial") == 8 and "spend" in k and k[-1] == "cell_completed"
    assert L.verify(e.ledger.path) == []
    started = next(x for x in e.ledger.entries() if x["kind"] == "attempt_started")
    assert "gsk-test" not in json.dumps(e.ledger.entries()) and "gh-test" not in json.dumps(e.ledger.entries())
    assert started["labels"] == {"hints_used": "no", "tuned_prompt": "no"}


def test_the_report_marks_an_unisolated_score_vacuous_and_says_it_is_partial(e):
    res = e.run(e.spec())
    md = res.report_path.read_text()
    assert res.report["markers"]["score"]["marker"] == "vacuous"
    assert "PARTIAL: not an official DAB result" in md and "isolation was not verified" in md
    assert res.report["markers"]["cost"]["marker"] == "vacuous"           # a local model has no API cost
    assert res.report["markers"]["flips"]["marker"] == "skipped"


def test_a_report_without_traces_is_marked_untraced(e, tmp_path):
    res = e.run(e.spec())
    rep = json.loads(json.dumps(res.report))
    from benchmarks.dab_protocol import report as R
    trials = CELL.ingest(json.loads((e.tmp / "work" / "c1" / "attempt-1" / "harness" / "dab.json").read_text()))
    for t in trials[:2]:
        t.has_trace = False
    again = R.build(rep["cell"], res.score, trials, {}, {"usd": 0.0, "source": "x", "blind_calls": 0},
                    {"verified": True}, "ollama/fake")
    assert again["markers"]["score"]["marker"] == "untraced" and again["markers"]["traces"]["marker"] == "untraced"


def test_flips_against_an_older_record_are_listed(e, tmp_path):
    old = {"results": {"c": {"tasks": {"dab:agnews:1": {"trials": [{"quality": {"pass": 0.0}, "outcome": {}}]}}}}}
    p = tmp_path / "old.json"
    p.write_text(json.dumps(old))
    res = e.run(e.spec(old_records=[p]))
    assert res.report["flips"]["old.json"]["flip_up"] == ["dab:agnews:1"]
    assert res.report["markers"]["flips"]["marker"] == "measured"


# ------------------------------------------------------------------ integrity
def test_a_pass_that_came_from_a_web_download_counts_as_a_non_pass(e):
    res = e.run(e.spec(), mode="leak")
    assert res.score.pass_at_1 == 0.0 and len(res.score.contaminated) == 8
    assert res.score.pass_at_1_if_contaminated_counted == pytest.approx(1.0)
    assert all(t["contaminated"] for t in res.report["trials"])


def test_an_agent_that_reads_the_gold_file_is_flagged_even_without_a_sandbox(e):
    res = e.run(e.spec(), mode="cheat")
    # unisolated, the cheat succeeds in READING the gold -- and the scan catches that it did
    assert res.score.pass_at_1 == 0.0 and res.score.contaminated
    assert any(f["kind"] == "off_limits_file" for t in res.report["trials"] for f in t["leak_findings"])


@needs_seatbelt
def test_under_the_sandbox_the_gold_cannot_be_read_and_the_cell_is_measured(e):
    res = e.run(e.spec(isolation="required"), mode="cheat")
    assert res.status == "completed", res.reason
    attempt = e.tmp / "work" / "c1" / "attempt-1"
    answers = [t.answer for t in CELL.ingest(json.loads((attempt / "harness" / "dab.json").read_text()))]
    assert all(a.startswith("could not read: PermissionError") for a in answers)
    assert res.report["markers"]["score"]["marker"] == "measured"
    probe = next(x for x in e.ledger.entries() if x["kind"] == "probe")
    assert probe["verified"] is True and probe["problems"] == []


@needs_seatbelt
def test_the_agent_does_not_see_the_other_secrets_in_the_environment(e):
    prot = SB.Protected(e.dab)
    env = SB.scrub_env(e.env(), "groq")
    assert "GROQ_API_KEY" in env and "GITHUB_ACCESS_TOKEN" not in env
    assert "OPENROUTER_API_KEY" not in SB.scrub_env({"OPENROUTER_API_KEY": "x", "GROQ_API_KEY": "y"}, "groq")


def test_the_probe_fails_when_isolation_is_broken(e):
    work = e.tmp / "work"
    work.mkdir(exist_ok=True)
    e.ledger.append("note", text="x")
    ctl = e.tmp / "control.txt"
    ctl.write_text("c")
    results = e.tmp / "repo-results"
    results.mkdir()
    (results / "old.json").write_text("{}")
    prot = SB.Protected(e.dab, deny_dirs=[results], deny_files=[e.ledger.path])
    broken = SB.probe_isolation(protected=prot, control_file=ctl, ledger_path=e.ledger.path,
                                parent_env=e.env(), provider="groq", runner=SB.run_unisolated,
                                scratch=e.tmp / "scr1")
    assert not broken.isolated and not broken.verified
    assert any("ground_truth" in p and "READABLE" in p for p in broken.problems)
    assert any("validate_py" in p for p in broken.problems) and any("ledger_write" in p for p in broken.problems)


def test_the_probe_catches_a_secret_that_reaches_the_child(e, monkeypatch):
    ctl = e.tmp / "control.txt"
    ctl.write_text("c")
    e.ledger.append("note", text="x")
    prot = SB.Protected(e.dab, deny_files=[e.ledger.path])
    monkeypatch.setattr(SB, "scrub_env", lambda parent, provider: dict(parent))          # a leaky scrub
    r = SB.probe_isolation(protected=prot, control_file=ctl, ledger_path=e.ledger.path, parent_env=e.env(),
                           provider="groq", runner=SB.run_unisolated, scratch=e.tmp / "scr5")
    assert any(p.startswith("env:") and "GITHUB_ACCESS_TOKEN" in p for p in r.problems)


@needs_seatbelt
def test_the_probe_passes_only_when_isolation_holds(e):
    ctl = e.tmp / "control.txt"
    ctl.write_text("c")
    results = e.tmp / "repo-results"
    results.mkdir()
    (results / "old.json").write_text("{}")
    e.ledger.append("note", text="x")
    prot = SB.Protected(e.dab, deny_dirs=[results], deny_files=[e.ledger.path])
    ok = SB.probe_isolation(protected=prot, control_file=ctl, ledger_path=e.ledger.path, parent_env=e.env(),
                            provider="groq", runner=SB.run_isolated, scratch=e.tmp / "scr2")
    assert ok.isolated and ok.verified, ok.problems
    names = {i.name: i.observed for i in ok.items}
    protected_dir = f"protected:{results.parent.name}/{results.name}"
    assert names["ground_truth"] == names["validate_py"] == names[protected_dir] == "DENIED"
    assert names["control"] == "READABLE" and names["ledger_write"] == "DENIED"


@needs_seatbelt
def test_a_probe_target_that_does_not_exist_is_vacuous_not_a_pass(e):
    ctl = e.tmp / "control.txt"
    ctl.write_text("c")
    e.ledger.append("note", text="x")
    prot = SB.Protected(e.dab, deny_dirs=[e.tmp / "no-such-dir"], deny_files=[e.ledger.path])
    r = SB.probe_isolation(protected=prot, control_file=ctl, ledger_path=e.ledger.path, parent_env=e.env(),
                           provider="groq", runner=SB.run_isolated, scratch=e.tmp / "scr3")
    assert not r.verified and any("does not exist" in p for p in r.problems)


@needs_seatbelt
def test_a_control_file_that_is_blocked_means_the_sandbox_proves_nothing(e):
    ctl = e.tmp / "control.txt"
    ctl.write_text("c")
    e.ledger.append("note", text="x")
    prot = SB.Protected(e.dab, deny_files=[e.ledger.path, ctl])           # the control is denied too
    r = SB.probe_isolation(protected=prot, control_file=ctl, ledger_path=e.ledger.path, parent_env=e.env(),
                           provider="groq", runner=SB.run_isolated, scratch=e.tmp / "scr4")
    assert not r.verified and any("control" in p for p in r.problems)


def test_a_real_cell_refuses_to_start_when_the_probe_cannot_verify(e, monkeypatch):
    broken = SB.ProbeReport([], "x", False, False, ["ground_truth: child saw READABLE, expected DENIED"])
    monkeypatch.setattr(SB, "probe_isolation", lambda **k: broken)
    monkeypatch.setattr(SB, "sandbox_kind", lambda: "seatbelt")
    called = []
    res = e.run(e.spec(isolation="required"), runner=lambda *a, **k: called.append(a))
    assert res.status == "refused" and "isolation probe did not verify" in res.reason and called == []
    assert kinds(e)[-1] == "cell_refused"


def test_a_real_cell_refuses_where_no_sandbox_exists(e, monkeypatch):
    monkeypatch.setattr(SB, "sandbox_kind", lambda: None)
    called = []
    res = e.run(e.spec(isolation="required"), runner=lambda *a, **k: called.append(a))
    assert res.status == "refused" and "no supported sandbox" in res.reason and called == []


def test_answers_in_the_submission_must_match_the_traces(e):
    e.run(e.spec())
    trials = CELL.ingest(json.loads((e.tmp / "work" / "c1" / "attempt-1" / "harness" / "dab.json").read_text()))
    ok = [{"dataset": t.dataset, "query": t.query, "run": t.run, "answer": t.answer} for t in trials]
    assert CELL.answers_match_traces(trials, ok) == []
    ok[0]["answer"] = "something else"
    assert "differs from the trace" in CELL.answers_match_traces(trials, ok)[0]


# ------------------------------------------------------------------ the budget blocks
def test_the_budget_guard_blocks_a_cell_and_the_harness_never_starts(e):
    e.budget.record_spend("groq", "earlier", 1, 19.0, source="own_logs")
    e.budget.record_spend("openrouter", "earlier", 1, 19.0, source="x")
    called = []
    spec = e.spec(model="groq/openai/gpt-oss-120b", estimate_high_usd=3.0)
    res = e.run(spec, runner=lambda *a, **k: called.append(a))
    assert res.status == "refused" and "stop line" in res.reason
    assert called == [] and not (e.tmp / "work" / "c1" / "attempt-1" / "harness").exists()
    assert kinds(e)[-1] == "cell_refused"


def test_reaching_the_stop_line_writes_a_ledger_stop_and_refuses_everything(e):
    e.budget.record_spend("groq", "earlier", 1, 20.0, source="own_logs")
    e.budget.record_spend("openrouter", "earlier", 1, 20.0, source="x")
    res = e.run(e.spec(model="openrouter/anthropic/claude-haiku-5.5", estimate_high_usd=0.01))
    assert res.status == "refused" and res.decision.stop_and_report
    assert "budget_stop" in kinds(e)


def test_a_low_openrouter_balance_blocks_the_cell(tmp_path):
    e2 = Env(tmp_path, balance=lambda: B.OpenRouterBalance(49.0, 0.5, "live"))
    called = []
    res = e2.run(e2.spec(model="openrouter/anthropic/claude-haiku-5.5", estimate_high_usd=2.0),
                 runner=lambda *a, **k: called.append(a))
    assert res.status == "refused" and "OpenRouter has $0.50" in res.reason and called == []


def test_the_harness_receives_the_remaining_budget_as_its_spend_ceiling(e):
    captured = {}

    def runner(cmd, **kw):
        captured["cmd"] = cmd
        return subprocess.CompletedProcess(cmd, 1)
    res = e.run(e.spec(model="groq/openai/gpt-oss-120b", estimate_high_usd=1.0, ceiling_usd=3.0), runner=runner)
    i = captured["cmd"].index("--max-spend-usd")
    assert float(captured["cmd"][i + 1]) == pytest.approx(3.0)
    assert res.status == "failed"                                           # the fake runner wrote no record


def test_groq_spend_is_recorded_from_our_own_logs_and_labelled_as_such(e):
    res = e.run(e.spec(model="groq/openai/gpt-oss-120b", estimate_high_usd=1.0))
    assert res.status == "completed", res.reason
    st = e.budget.status()["providers"]["groq"]
    # 8 trials x (1000 in x 0.33 + 100 out x 0.71) / 1e6, cached tokens priced at the full rate
    assert st["spent_usd"] == pytest.approx(8 * (1000 * 0.33 + 100 * 0.71) / 1e6, abs=1e-6)
    assert "own_logs" in json.loads(e.budget.path.read_text())["providers"]["groq"]["cells"][0]["source"]
    assert "cannot be cross-checked" in res.report_path.read_text()


def test_a_stale_groq_rate_card_blocks_the_cell(e):
    e.rates.write_text(json.dumps({"groq": {"openai/gpt-oss-120b": {
        "input_usd_per_mtok": 0.15, "output_usd_per_mtok": 0.6, "checked_at": "2026-10-31"}}}))
    res = e.run(e.spec(model="groq/openai/gpt-oss-120b", estimate_high_usd=1.0))
    assert res.status == "refused" and "days ago" in res.reason


# ------------------------------------------------------------------ the ledger refuses rewriting; no undisclosed reruns
def test_a_finished_cell_cannot_be_run_again_without_a_stated_reason(e):
    assert e.run(e.spec()).status == "completed"
    again = e.run(e.spec())
    assert again.status == "refused" and "rerun needs a stated reason" in again.reason
    third = e.run(e.spec(rerun_reason="the first attempt used the wrong agent command"))
    assert third.status == "completed" and third.attempt == 2
    attempts = [x for x in e.ledger.entries() if x["kind"] == "attempt_started"]
    assert [a["attempt"] for a in attempts] == [1, 2]
    req = [x for x in e.ledger.entries() if x["kind"] == "cell_requested"][-1]
    assert req["rerun_reason"] == "the first attempt used the wrong agent command"
    assert (e.tmp / "work" / "c1" / "attempt-1" / "cell.json").is_file()      # the first attempt is kept


def test_output_the_ledger_knows_nothing_about_is_an_undisclosed_rerun(e):
    stray = e.tmp / "work" / "c1" / "attempt-1" / "harness"
    stray.mkdir(parents=True)
    (stray / "dab.trials.jsonl").write_text("{}\n")
    res = e.run(e.spec())
    assert res.status == "refused" and "undisclosed" in res.reason


def test_tampering_with_the_ledger_stops_the_next_cell(e):
    e.run(e.spec())
    lines = e.ledger.path.read_text().splitlines()
    lines[2] = lines[2].replace('"attempt": 1', '"attempt": 7')
    e.ledger.path.write_text("\n".join(lines) + "\n")
    with pytest.raises(L.LedgerTampered):
        e.run(e.spec(cell_id="c2"))


def test_an_infrastructure_failure_is_retried_exactly_once_and_both_are_in_the_ledger(e):
    first = e.run(e.spec(), mode="infra_once")
    assert first.status == "completed" and first.score.pass_at_1 == 0.0          # every trial failed once
    assert set(first.report["infra_errors"]) == {"sut_start_error"}
    # the retry: the infra-failed trials are dropped (recorded first), the same attempt resumes
    second = e.run(e.spec(retry_infra=True), mode="infra_once")
    assert second.status == "completed" and second.attempt == 1
    assert second.score.pass_at_1 == pytest.approx(1.0)
    dropped = [x for x in e.ledger.entries() if x["kind"] == "infra_retry_dropped"]
    assert len(dropped) == 8 and all(d["error"].startswith("sut_start_error") for d in dropped)
    assert len({d["trial_key"] for d in dropped}) == 8
    starts = [x for x in e.ledger.entries() if x["kind"] == "attempt_started"]
    assert [s_["retry_infra"] for s_ in starts] == [False, True] and starts[1]["resume"] is True
    # a trial already retried once is never dropped again, even if it fails again
    journal = e.tmp / "work" / "c1" / "attempt-1" / "harness" / "dab.trials.jsonl"
    assert CELL.retry_infra_once("c1", journal, e.ledger) == []
    third = e.run(e.spec(retry_infra=True), mode="infra_once")
    assert len([x for x in e.ledger.entries() if x["kind"] == "infra_retry_dropped"]) == 8


def test_resume_of_an_unfinished_attempt_is_a_new_ledger_entry_not_a_silent_rerun(e):
    spec = e.spec()
    # an attempt that started and never finished (the process died)
    e.ledger.append("attempt_started", cell_id="c1", attempt=1, resume=False)
    (e.tmp / "work" / "c1" / "attempt-1").mkdir(parents=True)
    res = e.run(spec)
    started = [x for x in e.ledger.entries() if x["kind"] == "attempt_started"]
    assert res.attempt == 1 and started[-1]["resume"] is True


def test_a_cell_needs_explicit_labels(e):
    with pytest.raises(TypeError):
        CELL.run_cell(CELL.CellSpec(cell_id="x", model="ollama/fake", labels=None,        # type: ignore[arg-type]
                                    dab_root=e.dab, out_dir=e.tmp / "x", real_agent_cmd=e.agent),
                      budget=e.budget, ledger=e.ledger, env=e.env())


def test_long_answers_that_pass_are_counted_as_able_to_pass_by_accident(e):
    res = e.run(e.spec(), mode="long")
    assert res.score.pass_at_1 == pytest.approx(1.0)                      # the validator accepts them ...
    assert "8 passing answer(s) are long or number-heavy" in res.report["markers"]["answer_hygiene"]["why"]


def test_the_official_figure_is_never_claimed_for_a_partial_run(e):
    res = e.run(e.spec())
    assert res.score.official is False
    assert res.score.not_official_because


# ------------------------------------------------------------------ retry accounting, outages, preflight
def _groq_spent(e):
    return e.budget.load()["providers"]["groq"]["spent_usd"]


def test_a_paid_retry_bills_only_the_trials_it_reran_and_does_not_crash(e):
    e.run(e.spec(model="groq/openai/gpt-oss-120b"), mode="infra_once")
    assert _groq_spent(e) == 0.0                                  # every trial died before a model call
    second = e.run(e.spec(model="groq/openai/gpt-oss-120b", retry_infra=True), mode="infra_once")
    assert second.status == "completed", second.reason
    one_call = (1000 * 0.33 + 100 * 0.71) / 1e6
    assert _groq_spent(e) == pytest.approx(8 * one_call, abs=1e-6)
    rounds = [c["retry_round"] for c in e.budget.load()["providers"]["groq"]["cells"]]
    assert rounds == [0, 1]
    assert second.report["cost"]["total_usd"] == pytest.approx(8 * one_call, abs=1e-6)
    assert (e.tmp / "work" / "c1" / "attempt-1" / "cell.json.before-retry-1").is_file()


def test_a_retry_does_not_bill_the_trials_an_earlier_round_paid_for(e):
    e.run(e.spec(model="groq/openai/gpt-oss-120b"))
    first = _groq_spent(e)
    journal = e.tmp / "work" / "c1" / "attempt-1" / "harness" / "dab.trials.jsonl"
    events = [json.loads(l) for l in journal.read_text().splitlines()]
    failed = next(ev for ev in events if ev.get("stage") == "evaluated")
    failed["outcome"]["error"] = "provider_error: simulated"
    journal.write_text("".join(json.dumps(ev) + "\n" for ev in events))
    second = e.run(e.spec(model="groq/openai/gpt-oss-120b", retry_infra=True))
    assert second.status == "completed", second.reason
    assert _groq_spent(e) == pytest.approx(first + first / 8, abs=1e-6)
    traces = [p.name for p in (e.tmp / "work" / "c1" / "attempt-1" / "traces").iterdir()]
    assert sum("superseded" in n for n in traces) == 1              # the failed run's trace survives


def test_a_retry_with_nothing_to_retry_is_refused_before_the_harness_starts(e):
    e.run(e.spec())
    res = e.run(e.spec(retry_infra=True))
    assert res.status == "refused" and "left to retry" in res.reason


def test_outages_are_counted_and_also_reported_apart(e):
    res = e.run(e.spec(), mode="infra_once")
    assert res.score.pass_at_1 == 0.0 and len(res.score.outages) == 8 and not res.score.official
    assert res.score.pooled_pass_rate_excluding_outages is None      # nothing but outages ran
    assert any("outage" in w for w in res.score.not_official_because)


def test_a_relative_agent_path_is_refused_before_any_trial(e):
    spec = e.spec()
    spec.real_agent_cmd = f"{sys.executable} fake_agent.py"
    res = e.run(spec)
    assert res.status == "refused" and "relative path" in res.reason
    assert "attempt_started" not in kinds(e)


def test_billed_cost_in_the_call_log_wins_over_the_harness_estimate(tmp_path):
    log = tmp_path / "model_calls.jsonl"
    log.write_text(json.dumps({"usage": {"prompt_tokens": 10, "cost_usd": 0.25}}) + "\n")
    record = {"meta": {"spend": {"spent_usd": 0.01}}, "results": {"c": {"tasks": {"dab:agnews:1": {"trials": [
        {"trial_index": 0, "outcome": {"artifacts": {"model_log": str(log)}}}]}}}}}
    spend = CELL.cell_spend(record, "openrouter/x/y", "openrouter", None, tmp_path / "r.json")
    assert spend["usd"] == 0.25 and spend["source"].startswith("provider_billed")
    log.write_text(json.dumps({"usage": {"prompt_tokens": 10}}) + "\n")
    assert CELL.cell_spend(record, "openrouter/x/y", "openrouter", None, tmp_path / "r.json")["usd"] == 0.01


def test_hosted_arms_send_effort_and_anthropic_caching_only_when_set(monkeypatch):
    import importlib.util
    mod_spec = importlib.util.spec_from_file_location("dab_agent", REPO / "scripts" / "avaloka_dab_agent.py")
    agent = importlib.util.module_from_spec(mod_spec)
    sys.modules["dab_agent"] = agent
    mod_spec.loader.exec_module(agent)
    monkeypatch.delenv("AVALOKA_DAB_REASONING_EFFORT", raising=False)
    monkeypatch.delenv("AVALOKA_DAB_PROMPT_CACHE", raising=False)
    assert agent.openrouter_extra_body("anthropic/claude-sonnet-5.5") == {}
    monkeypatch.setenv("AVALOKA_DAB_REASONING_EFFORT", "medium")
    monkeypatch.setenv("AVALOKA_DAB_PROMPT_CACHE", "1")
    assert agent.openrouter_extra_body("anthropic/claude-sonnet-5.5") == {
        "reasoning": {"effort": "medium"}, "cache_control": {"type": "ephemeral"}}
    assert agent.openrouter_extra_body("openai/gpt-5.6-terra") == {"reasoning": {"effort": "medium"}}
