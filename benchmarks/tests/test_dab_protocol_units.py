"""Scoring, ledger, budget, selector, classifier: each with a case that makes it fail."""

from __future__ import annotations

import json
import sys
from datetime import date
from pathlib import Path

import pytest

from benchmarks.dab_protocol import budget as B
from benchmarks.dab_protocol import classify as C
from benchmarks.dab_protocol import ledger as L
from benchmarks.dab_protocol import protocol as P
from benchmarks.dab_protocol import report as R
from benchmarks.dab_protocol import selector as S

HINT = P.Labels(hints_used=True, tuned_prompt=False)
NOHINT = P.Labels(hints_used=False, tuned_prompt=False)


def rows(spec):
    """spec: {(dataset, query): [pass, pass, ...]}"""
    return [P.TrialRow(d, q, i, bool(p)) for (d, q), ps in spec.items() for i, p in enumerate(ps)]


# ------------------------------------------------------------------ the official scoring
def test_pass_at_1_is_mean_over_datasets_of_mean_over_queries():
    # dataset A: query 1 passes 5/5, query 2 passes 0/5 -> A = 0.5
    # dataset B: one query passing 1/5 -> B = 0.2.  Mean over datasets = 0.35.
    # The pooled trial rate is (5 + 0 + 1) / 15 = 0.4, which is NOT the official figure.
    spec = {("A", "1"): [1] * 5, ("A", "2"): [0] * 5, ("B", "1"): [1, 0, 0, 0, 0]}
    s = P.score(rows(spec), {"A": ["1", "2"], "B": ["1"]}, HINT)
    assert s.pass_at_1 == pytest.approx(0.35)
    assert s.pooled_pass_rate == pytest.approx(0.4)
    assert s.datasets["A"].pass_at_1 == pytest.approx(0.5)


def test_a_dataset_with_many_queries_does_not_outweigh_one_with_few():
    spec = {("big", str(i)): [1] * 5 for i in range(1, 9)} | {("small", "1"): [0] * 5}
    s = P.score(rows(spec), {"big": [str(i) for i in range(1, 9)], "small": ["1"]}, HINT)
    assert s.pass_at_1 == pytest.approx(0.5)          # pooled would be 40/45


def test_a_missing_trial_counts_as_a_non_pass_and_the_excluding_figure_is_beside_it():
    spec = {("A", "1"): [1, 1, 1, 1]}                                 # run 4 never happened
    s = P.score(rows(spec), {"A": ["1"]}, HINT)
    assert s.pass_at_1 == pytest.approx(0.8) and s.pass_at_1_excluding_missing == pytest.approx(1.0)
    assert s.missing == [("A", "1", 4)] and not s.official
    assert any("missing" in w for w in s.not_official_because)


def test_a_contaminated_pass_counts_as_a_non_pass():
    r = rows({("A", "1"): [1] * 5})
    r[0].contaminated = True
    s = P.score(r, {"A": ["1"]}, HINT)
    assert s.pass_at_1 == pytest.approx(0.8) and s.pass_at_1_if_contaminated_counted == pytest.approx(1.0)
    assert s.contaminated == [("A", "1", 0)]


def test_a_rerun_of_a_trial_is_ignored_not_substituted():
    r = rows({("A", "1"): [0] * 5}) + [P.TrialRow("A", "1", 0, True)]   # a second run 0 that passed
    s = P.score(r, {"A": ["1"]}, HINT)
    assert s.pass_at_1 == 0.0 and s.duplicate_runs == [("A", "1", 0)]


def test_only_the_whole_benchmark_with_five_runs_is_official():
    ids = {f"d{i}": [str(q) for q in range(1, 6 if i < 6 else 5)] for i in range(12)}      # 54 queries: 6x5 + 6x4
    assert sum(len(v) for v in ids.values()) == 54
    full = [P.TrialRow(d, q, r, True) for d, qs in ids.items() for q in qs for r in range(5)]
    assert P.score(full, ids, HINT).official
    assert not P.score(full, ids, HINT, sandbox_verified=False).official
    assert not P.score([x for x in full if x.run < 3], ids, HINT, expected_runs=3).official     # 3 runs
    some = {d: qs for d, qs in list(ids.items())[:4]}
    assert not P.score([x for x in full if x.dataset in some], some, HINT).official            # a subset


def test_wilson_interval_matches_known_values():
    lo, hi = P.wilson(5, 10)
    assert lo == pytest.approx(0.2366, abs=1e-3) and hi == pytest.approx(0.7634, abs=1e-3)
    assert P.wilson(0, 10)[0] == 0.0 and P.wilson(10, 10)[1] == 1.0
    assert P.wilson(0, 0) is None


def test_hints_and_no_hints_are_never_pooled():
    cells = [(HINT, rows({("A", "1"): [1] * 5})), (NOHINT, rows({("A", "1"): [0] * 5})),
             (HINT, rows({("A", "2"): [1] * 5}))]
    out = P.score_by_label(cells, {"A": ["1", "2"]})
    assert set(out) == {"hints=yes,tuned=no", "hints=no,tuned=no"}
    assert out["hints=no,tuned=no"].pass_at_1 == 0.0
    assert out["hints=yes,tuned=no"].pass_at_1 == pytest.approx(1.0)


def test_labels_must_be_explicit_booleans():
    with pytest.raises(TypeError):
        P.Labels(hints_used="yes", tuned_prompt=False)          # type: ignore[arg-type]
    with pytest.raises(TypeError):
        P.Labels(hints_used=None, tuned_prompt=False)           # type: ignore[arg-type]


def test_a_long_or_number_heavy_answer_is_flagged_as_able_to_pass_by_accident():
    assert P.answer_hygiene("The answer is 42.").ok
    long = P.answer_hygiene("values " + " ".join(str(i) for i in range(30)))
    assert not long.ok and long.numbers >= 30
    assert not P.answer_hygiene("x" * 2000).ok and not P.answer_hygiene("  ").ok


# ------------------------------------------------------------------ the ledger
def test_ledger_chains_and_verifies(tmp_path):
    led = L.RunLedger(tmp_path / "l.jsonl")
    led.append("note", text="a")
    led.append("cell_requested", cell_id="c1")
    assert L.verify(led.path) == [] and [e["seq"] for e in led.entries()] == [0, 1]


def test_editing_a_line_breaks_the_chain_and_blocks_further_appends(tmp_path):
    led = L.RunLedger(tmp_path / "l.jsonl")
    for i in range(3):
        led.append("note", text=str(i))
    lines = led.path.read_text().splitlines()
    lines[1] = lines[1].replace('"text": "1"', '"text": "rewritten"')
    led.path.write_text("\n".join(lines) + "\n")
    assert any("hash" in p for p in L.verify(led.path))
    with pytest.raises(L.LedgerTampered):
        led.append("note", text="after")
    with pytest.raises(L.LedgerTampered):
        L.RunLedger(led.path)


def test_removing_the_last_line_is_caught_by_the_head_sidecar(tmp_path):
    led = L.RunLedger(tmp_path / "l.jsonl")
    for i in range(3):
        led.append("note", text=str(i))
    led.path.write_text("".join(l + "\n" for l in led.path.read_text().splitlines()[:-1]))
    assert any("sidecar" in p for p in L.verify(led.path))


def test_removing_a_middle_line_breaks_the_chain(tmp_path):
    led = L.RunLedger(tmp_path / "l.jsonl")
    for i in range(4):
        led.append("note", text=str(i))
    ls = led.path.read_text().splitlines()
    led.path.write_text("\n".join([ls[0], ls[2], ls[3]]) + "\n")
    assert L.verify(led.path)


def test_the_ledger_has_no_update_or_delete_and_rejects_unknown_kinds(tmp_path):
    led = L.RunLedger(tmp_path / "l.jsonl")
    assert not any(hasattr(led, n) for n in ("update", "delete", "remove", "rewrite", "truncate", "pop"))
    with pytest.raises(L.LedgerError):
        led.append("made_up_kind")
    with pytest.raises(L.LedgerError):
        led.append("note", seq=99)
    with pytest.raises(L.LedgerError):
        led.append("note", hash="x")


# ------------------------------------------------------------------ the budget
def fresh(tmp_path, balance=None, today=date(2026, 12, 6)):
    b = B.Budget(tmp_path / "budget.json", balance_fetcher=balance or (lambda: B.OpenRouterBalance(40.0, 40.0, "live")),
                 today=today)
    b.init()
    return b


def test_budget_refuses_a_cell_whose_estimate_would_pass_the_stop_line(tmp_path):
    b = fresh(tmp_path)
    b.record_spend("groq", "c0", 1, 19.0, source="own_logs")
    b.record_spend("openrouter", "c0", 1, 19.0, source="x")                # 38 spent, stop at 40
    d = b.authorize("groq", estimate_high_usd=2.5, cell_ceiling_usd=5)
    assert not d.allowed and "stop line" in d.reason
    ok = b.authorize("openrouter", estimate_high_usd=1.0, cell_ceiling_usd=5)
    assert ok.allowed and ok.max_spend_usd == pytest.approx(1.0)           # allocation left is 1.0


def test_max_spend_passed_to_the_harness_is_the_smallest_of_the_three_limits(tmp_path):
    b = fresh(tmp_path)
    d = b.authorize("groq", 1.0, cell_ceiling_usd=3.0)
    assert d.max_spend_usd == pytest.approx(3.0)
    b.record_spend("groq", "c0", 1, 18.0, source="own_logs")
    assert b.authorize("groq", 1.0, cell_ceiling_usd=3.0).max_spend_usd == pytest.approx(2.0)   # provider allocation


def test_the_stop_line_stops_everything_and_says_so(tmp_path):
    b = fresh(tmp_path)
    b.record_spend("groq", "c0", 1, 20.0, source="own_logs")
    out = b.record_spend("openrouter", "c0", 1, 20.0, source="x")
    assert out["stopped"] and b.status()["stopped"]
    d = b.authorize("openrouter", 0.01, 1.0)
    assert not d.allowed and d.stop_and_report and "report" in d.reason


def test_a_provider_allocation_is_enforced_unless_the_reserve_is_asked_for(tmp_path):
    b = fresh(tmp_path)
    b.record_spend("groq", "c0", 1, 19.5, source="own_logs")
    assert not b.authorize("groq", 1.0, 5.0).allowed
    assert b.authorize("groq", 1.0, 5.0, use_reserve=True).allowed


def test_openrouter_balance_is_reread_for_every_cell_and_blocks_when_low(tmp_path):
    calls = []

    def fetch():
        calls.append(1)
        return B.OpenRouterBalance(key_remaining=49.0, credits_remaining=0.8, source="live")
    b = fresh(tmp_path, balance=fetch)
    d = b.authorize("openrouter", 1.0, 5.0)
    assert not d.allowed and "0.80" in d.reason and "lower of key and account" in d.reason
    assert b.authorize("openrouter", 0.5, 5.0).allowed
    assert len(calls) == 2                                               # re-read each time


def test_an_unreadable_openrouter_balance_refuses_rather_than_spending_blind(tmp_path):
    b = fresh(tmp_path, balance=lambda: B.OpenRouterBalance(None, None, "unavailable", "key endpoint: URLError"))
    d = b.authorize("openrouter", 0.1, 1.0)
    assert not d.allowed and "not spending blind" in d.reason


def test_groq_is_not_balance_checked_and_says_its_source_is_own_logs(tmp_path):
    b = fresh(tmp_path, balance=lambda: pytest.fail("Groq must not call the OpenRouter endpoint"))
    assert b.authorize("groq", 1.0, 5.0).allowed
    assert "own_logs" in b.status()["providers"]["groq"]["source"]


def test_spend_for_one_attempt_cannot_be_recorded_twice(tmp_path):
    b = fresh(tmp_path)
    b.record_spend("groq", "c1", 1, 1.0, source="own_logs")
    with pytest.raises(B.BudgetRefused):
        b.record_spend("groq", "c1", 1, 1.0, source="own_logs")
    b.record_spend("groq", "c1", 2, 1.0, source="own_logs")


def test_a_stale_rate_card_is_not_trusted_for_a_spend_decision(tmp_path):
    b = fresh(tmp_path, today=date(2026, 12, 6))
    old = {"groq": {"openai/gpt-oss-120b": {"checked_at": "2026-10-31"}}}
    assert "days ago" in b.rate_problem("groq", "openai/gpt-oss-120b", old)
    new = {"groq": {"openai/gpt-oss-120b": {"checked_at": "2026-12-03"}}}
    assert b.rate_problem("groq", "openai/gpt-oss-120b", new) is None
    assert "no rate card" in b.rate_problem("groq", "other/model", new)


def test_budget_is_never_reinitialised_and_needs_an_estimate(tmp_path):
    b = fresh(tmp_path)
    with pytest.raises(B.BudgetRefused):
        b.init()
    assert not b.authorize("groq", None, 1.0).allowed       # type: ignore[arg-type]


def test_balance_fetch_never_returns_or_prints_the_key(monkeypatch, capsys):
    monkeypatch.setenv("OPENROUTER_API_KEY", "sk-or-SECRET-VALUE")
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", lambda *a, **k: (_ for _ in ()).throw(OSError("down")))
    bal = B.fetch_openrouter_balance()
    out = capsys.readouterr()
    assert bal.source == "unavailable"
    assert "SECRET" not in repr(bal) and "SECRET" not in out.out + out.err
    monkeypatch.delenv("OPENROUTER_API_KEY")
    assert B.fetch_openrouter_balance().detail == "OPENROUTER_API_KEY is not set"


# ------------------------------------------------------------------ the selector
IDS = [f"dab:{d}:{q}" for d, n in zip(("agnews", "bookreview", "crmarenapro", "DEPS_DEV_V1", "GITHUB_REPOS",
                                        "googlelocal", "music_brainz_20k", "PANCANCER_ATLAS", "PATENTS",
                                        "stockindex", "stockmarket", "yelp"),
                                       (4, 3, 13, 2, 4, 4, 3, 3, 3, 3, 5, 7)) for q in range(1, n + 1)]


def test_subset_has_one_per_dataset_at_twelve_and_is_deterministic():
    a, b = S.select_subset(IDS), S.select_subset(list(reversed(IDS)))
    assert a == b and len(a) == 12 and len({x.split(":")[1] for x in a}) == 12
    assert S.select_subset(IDS, seed=1) != S.select_subset(IDS, seed=2)


def test_larger_subsets_cover_every_dataset_and_favour_the_bigger_ones():
    s = S.select_subset(IDS, size=18)
    assert len(s) == 18 and len(set(s)) == 18 and len({x.split(":")[1] for x in s}) == 12
    from collections import Counter
    c = Counter(x.split(":")[1] for x in s)
    assert c["crmarenapro"] >= c["DEPS_DEV_V1"]


def test_a_subset_smaller_than_the_dataset_count_is_refused():
    with pytest.raises(ValueError):
        S.select_subset(IDS, size=11)


# ------------------------------------------------------------------ leakage and classification
def call(tool, **args):
    return {"tool_name": tool, "args": args, "result": {"success": True, "preview": "[1]"}}


def test_web_download_in_python_code_is_flagged_but_a_word_in_sql_is_not():
    assert C.leakage_findings([call("execute_python", code="import requests; requests.get('https://x')")])
    assert C.leakage_findings([call("execute_python", code="from datasets import load_dataset; load_dataset('x')")])
    assert not C.leakage_findings([call("query_db", sql="SELECT * FROM repos WHERE topic = 'kaggle'")])
    assert not C.leakage_findings([call("execute_python", code="df.groupby('a').sum()")])


def test_a_library_name_inside_a_data_path_is_not_a_download():
    # found by running the scanner over 300+ earlier traces: a repo path 'bower_components/curl/...'
    # in a code literal was flagged as a curl download
    assert not C.leakage_findings([call("execute_python", code="paths = ['examples/cujo/bower_components/curl/src/curl.js']")])
    assert not C.leakage_findings([call("execute_python", code="topic = 'kaggle'")])
    assert C.leakage_findings([call("execute_python", code="import subprocess; subprocess.run('curl -s https://x.org/a.csv')")])
    assert C.leakage_findings([call("execute_python", code="import kaggle; kaggle.api.dataset_download_files('x')")])
    assert C.leakage_findings([call("execute_python", code="!wget -q https://x.org/gt.csv")])


def test_reading_an_off_limits_file_is_flagged_from_any_tool():
    assert C.leakage_findings([call("execute_python", code="open('query1/ground_truth.csv')")])
    assert C.leakage_findings([call("execute_python", code="exec(open('/x/query_yelp/query3/validate.py').read())")])
    assert C.leakage_findings([call("query_db", sql="select 'leaderboard_submissions/'")])
    assert not C.leakage_findings([call("execute_python", code="open('query_dataset/a.json')")])


def trace(**kw):
    base = dict(task_id="dab:A:1", run=0, passed=False, answer="42", error=None, validator_reason="")
    base.update(kw)
    return C.TrialTrace(**base)


def test_a_pass_has_no_category():
    assert C.classify_trial(trace(passed=True)) is None


def test_infra_errors_are_classified_from_the_error_prefix():
    cat = C.classify_trial(trace(error="provider_error: tool_use_failed"))
    assert (cat.name, cat.method) == ("infra", "deterministic")


def test_no_answer_and_budget_termination_are_deterministic():
    assert C.classify_trial(trace(answer="")).name == "no_answer_or_limit"
    t = trace(events=[{"kind": "termination", "reason": "budget_exceeded"}])
    assert C.classify_trial(t).name == "no_answer_or_limit"


def test_validator_found_no_number_is_answer_formatting():
    cat = C.classify_trial(trace(answer="about a third", validator_reason="No number found in LLM output."))
    assert (cat.name, cat.method) == ("answer_formatting", "deterministic")


def test_many_failed_tool_calls_are_tool_errors():
    bad = {"tool_name": "query_db", "args": {"sql": "x"}, "result": {"success": False, "preview": "err"}}
    cat = C.classify_trial(trace(tool_calls=[bad, bad, bad, call("query_db", sql="y")]))
    assert cat.name == "tool_errors" and cat.method == "deterministic"


def test_an_empty_join_is_a_join_key_lead_and_is_marked_heuristic():
    empty = {"tool_name": "query_db", "args": {"sql": "SELECT * FROM a JOIN b ON a.k = b.k"},
             "result": {"success": True, "preview": "[]"}}
    cat = C.classify_trial(trace(tool_calls=[empty]))
    assert (cat.name, cat.method) == ("join_key", "heuristic")


def test_unstructured_text_questions_are_text_extraction_and_marked_heuristic():
    ev = [{"kind": "question_plan_created", "plan": {"unstructured_required": True}}]
    cat = C.classify_trial(trace(events=ev, tool_calls=[call("execute_python", code="df.t.str.contains('x')")]))
    assert (cat.name, cat.method) == ("text_extraction", "heuristic")


def test_what_the_rules_cannot_tell_is_marked_manual_needed_not_guessed():
    cat = C.classify_trial(trace(tool_calls=[call("query_db", sql="select 1")]))
    assert (cat.name, cat.method) == ("unclassified", "manual-needed")
    assert C.classify_trial(trace(has_trace=False)).method == "manual-needed"


def test_a_manual_assignment_is_marked_manual():
    cat = C.classify_trial(trace(), manual={"dab:A:1:0": "domain_knowledge"})
    assert (cat.name, cat.method) == ("domain_knowledge", "manual")


def test_a_missing_tool_log_is_untraced_not_empty(tmp_path):
    assert C.read_tool_log(tmp_path / "nope.jsonl") is None
    p = tmp_path / "t.jsonl"
    p.write_text("")
    assert C.read_tool_log(p) == []


# ------------------------------------------------------------------ reporting helpers
def test_flips_report_up_down_and_unstable():
    new = {"dab:A:1": 0.0, "dab:A:2": 1.0, "dab:A:3": 0.4, "dab:A:4": 0.8, "dab:A:5": 1.0}
    old = {"dab:A:1": 1.0, "dab:A:2": 0.0, "dab:A:3": 1.0, "dab:A:4": 1.0}
    f = R.flips(new, old)
    assert f["flip_down"] == ["dab:A:1", "dab:A:3"] and f["flip_up"] == ["dab:A:2"]
    assert f["unstable_in_new"] == ["dab:A:3", "dab:A:4"] and f["not_in_old"] == ["dab:A:5"]


def test_old_pass_rates_reads_an_earlier_record(tmp_path):
    rec = {"results": {"c": {"tasks": {"dab:A:1": {"trials": [{"quality": {"pass": 1.0}, "outcome": {}},
                                                              {"quality": {"pass": 0.0}, "outcome": {}}]},
                                       "dab:A:2": {"trials": [{"quality": {"pass": 1.0}, "outcome": {"error": "x"}}]}}}}}
    p = tmp_path / "old.json"
    p.write_text(json.dumps(rec))
    assert R.old_pass_rates(p) == {"dab:A:1": 0.5, "dab:A:2": 0.0}


def test_publication_redaction_strips_the_gold_answer_from_validator_reasons():
    rec = {"results": {"c": {"tasks": {"t": {"trials": [{"outcome": {"artifacts": {"evaluation": {
        "validator_reason": "Ground truth 'The Rundown' not found"}}}}]}}}}}
    out = R.redact_for_publication(rec)
    assert "Rundown" not in json.dumps(out) and "Rundown" in json.dumps(rec)


def test_a_recorded_rate_replaces_a_stale_file_rate_and_needs_its_source(tmp_path):
    b = fresh(tmp_path, today=date(2026, 12, 6))
    old = {"groq": {"openai/gpt-oss-120b": {"checked_at": "2026-10-31"}}}
    assert b.rate_problem("groq", "openai/gpt-oss-120b", old)
    with pytest.raises(B.BudgetRefused):
        b.set_rate("groq", "openai/gpt-oss-120b", input_usd_per_mtok=0.33, output_usd_per_mtok=0.71,
                   checked_at="2026-12-03", source=" ")
    b.set_rate("groq", "openai/gpt-oss-120b", input_usd_per_mtok=0.33, output_usd_per_mtok=0.71,
               cached_input_usd_per_mtok=0.17, checked_at="2026-12-03", source="the provider's model page")
    assert b.rate_problem("groq", "openai/gpt-oss-120b", old) is None
    assert b.load()["rates"]["groq"]["openai/gpt-oss-120b"]["source"] == "the provider's model page"
