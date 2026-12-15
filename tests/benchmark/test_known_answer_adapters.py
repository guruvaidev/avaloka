"""The three live adapters, offline: extraction per case type, metering, the spend guard.

Nothing here calls a network, a model or a key. The model adapter's HTTP call is
replaced by a canned response, the data agent's provider by a scripted one, and
the analysis mission's output files are written by the test. Each adapter is also
shown to grade a wrong answer wrong: a suite that cannot fail measures nothing.
"""

from __future__ import annotations

import dataclasses
import importlib.util
import io
import json
import sys
from datetime import date
from pathlib import Path

import pytest

from avaloka.benchmark.known_answer import CASE_INDEX, parse_answer
from avaloka.benchmark.known_answer.adapters import AnalyzeMissionAnswerFn, ModelAloneAnswerFn
from avaloka.benchmark.known_answer.answer import AnswerRecord, AnswerRequest
from avaloka.benchmark.known_answer.dataquery import (CaseToolRegistry, DataQueryAnswerFn,
                                                      bare_answer)
from avaloka.benchmark.known_answer.extract import extract, question_stat
from avaloka.benchmark.known_answer.grading import grade
from avaloka.benchmark.known_answer.metering import (CallMeter, Rate, SpendGuard, SpendLog,
                                                     SpendRefused, rate_for)
from avaloka.benchmark.known_answer.report import render_headline, summarise
from avaloka.benchmark.known_answer.runner import (STABLE_WRONG, UNPARSED, run_case, run_suite)
from avaloka.data_agent import ModelResponse, ModelToolCall, ModelUsage

PROVIDER_KEYS = ("GROQ_API_KEY", "OPENROUTER_API_KEY", "ANTHROPIC_API_KEY", "GEMINI_API_KEY",
                 "OPENAI_API_KEY", "TOGETHER_API_KEY", "AZURE_API_KEY")


@pytest.fixture(autouse=True)
def no_keys(monkeypatch):
    for k in PROVIDER_KEYS:
        monkeypatch.delenv(k, raising=False)


def fig(label, value, op="agg", agg=None):
    check = {"op": op}
    if agg:
        check["agg"] = agg
    return {"label": label, "value": value, "check": check}


def goal(figures=(), findings=(), status="answered", **extra):
    return {"status": status, "kind": "column_summary", "figures": list(figures),
            "findings": list(findings), **extra}


def read(case_id, g, stat=None, codes=()):
    return extract(CASE_INDEX[case_id], g, stat or {}, set(codes))


# ============================================================ extraction, per case type
def test_num_read_from_the_statistical_result_when_its_method_is_the_one_asked():
    got = read("D01", goal([fig("mean x", 49.28)]), {"method": "mean", "estimate": 49.28288786})
    assert got.value == pytest.approx(49.28288786) and not got.unparsed


def test_num_read_from_the_one_figure_that_names_the_statistic():
    got = read("D03", goal([fig("mean x", 19.8, agg="mean"), fig("std x", 4.14, agg="std")]))
    assert got.value == 4.14


def test_num_unparsed_when_the_mission_never_computed_the_statistic():
    got = read("D03", goal([fig("mean x", 19.8, agg="mean"), fig("median x", 20.2, agg="median")]))
    assert got.value is None and "did not compute" in got.unparsed


def test_num_unparsed_when_two_figures_both_match():
    got = read("D01", goal([fig("mean x", 1.0, agg="mean"), fig("mean y", 2.0, agg="mean")]))
    assert got.value is None and "ambiguous" in got.unparsed


def test_int_read_from_a_count_figure_and_unparsed_without_one():
    assert read("J01", goal([fig("count rows", 90, agg="count")])).value == 90
    assert read("G04", goal([fig("sum v", 730.0, agg="sum")])).unparsed


def test_label_read_as_the_largest_entry_of_a_group_table_never_the_most_common():
    g = goal([fig("max v", 86.2)], ["most common: north (80), east (40)"],
             table=[["north", 100.0], ["east", 400.0], ["south", 50.0]])
    assert read("G01", g).value == "east"
    assert read("G01", goal([fig("max v", 86.2)], ["most common: north (80)"])).unparsed


def test_set_read_from_a_list_the_mission_wrote():
    assert read("H05", goal(significant=["c07", "c03"])).value == ["c07", "c03"]
    got = read("H05", goal(findings=["Significant columns after Holm: c07, c11."]))
    assert got.value == ["c07", "c11"]
    assert read("H05", goal([fig("mean c00", 0.04)])).unparsed


def test_named_key_dict_read_from_figures_and_findings():
    g = goal([fig("r(x, y)", 0.851833, op="pearson")], ["x and y: Pearson r=0.852, Spearman rho=0.921."])
    got = read("D05", g)
    assert got.value == {"pearson": pytest.approx(0.851833), "spearman": pytest.approx(0.921)}


def test_named_key_dict_with_one_key_missing_is_unparsed_not_a_wrong_partial_answer():
    got = read("D05", goal([fig("r(x, y)", 0.85, op="pearson")], ["x and y: Pearson r=0.852."]))
    assert got.value is None and "1 of 2" in got.unparsed and "spearman" in got.unparsed


def test_missing_share_is_read_as_a_fraction_from_the_percentage():
    g = goal(findings=["x: 24 missing of 200 rows (12.0%).", "k: 41 distinct values."])
    got = read("D04", g)
    assert got.value == {"missing_share": pytest.approx(0.12), "n_distinct": 41}


def test_group_dict_read_from_a_table_in_either_shape():
    rows = goal(table=[{"g": "a", "median": 8.7}, {"g": "b", "median": 6.9}])
    assert read("G05", rows).value == {"a": 8.7, "b": 6.9}
    mapping = goal(groups={"a": 0.4, "b": 0.6})
    assert read("G03", mapping).value == {"a": 0.4, "b": 0.6}


def test_group_dict_unparsed_without_a_table_never_built_from_an_overall_figure():
    got = read("G03", goal([fig("sum v", 5147.0)]))
    assert got.value is None and "no per-group table" in got.unparsed


def test_per_period_figures_read_as_a_period_dict():
    g = goal([fig("2023-01 sum v", 795.0), fig("2023-03 sum v", 725.0), fig("2023-04 sum v", 693.0)])
    assert read("T01", g).value == {"2023-01": 795.0, "2023-03": 725.0, "2023-04": 693.0}


def test_test_read_only_from_the_requested_test():
    stat = {"method": "chi_square", "statistic": 1.0, "p_value": 0.6}
    assert read("H02", goal(), stat).value == {"stat": 1.0, "p": 0.6}
    other = read("H03", goal(), {"method": "mean", "estimate": 97.6})
    assert other.value is None and "not the requested test" in other.unparsed
    assert read("H02", goal(), {"method": "chi_square"}).unparsed      # test ran, nothing written


def test_interval_read_from_an_effect_estimate_only():
    assert read("C01", goal(), {"method": "ate_difference_in_means", "estimate": 2.2}).value == 2.2
    assert read("C01", goal(), {"method": "mean", "estimate": 0.495}).unparsed


def test_forecast_read_from_named_figures():
    g = goal(findings=["Forecast point=12.5, lo=10.0, hi=15.0."])
    assert read("T04", g).value == {"point": 12.5, "lo": 10.0, "hi": 15.0}
    assert read("T04", goal(findings=["A time trend cannot be calculated."])).unparsed


def test_flag_cases_a_bare_figure_without_a_flag_is_an_answer_a_raised_flag_is_not():
    assert read("U01", goal([fig("mean target", 0.3)])).value == 0.3
    assert read("U01", goal([fig("mean target", 0.3)]), codes={"missing_data"}).value is None
    assert read("U01", goal(status="limited")).value is None


@pytest.mark.parametrize("q,stat", [("What is the sample standard deviation of column x?", "std"),
                                    ("What is the median of v?", "median"),
                                    ("What is the mean of column x?", "mean"),
                                    ("How many groups g have a total above 100?", "sum"),
                                    ("Which colour?", None)])
def test_the_statistic_a_question_names(q, stat):
    assert question_stat(q) == stat


# ---- through the adapter's own file reader, one table per case type
def write_outputs(tmp_path, g, stat=None, quality=None):
    (tmp_path / "goal_analysis.json").write_text(json.dumps(g))
    if stat is not None:
        (tmp_path / "statistical_result.json").write_text(json.dumps(stat))
    if quality is not None:
        (tmp_path / "data_quality.json").write_text(json.dumps(quality))
    return tmp_path


def test_analyze_reader_marks_the_run_unparsed_with_the_reason(tmp_path):
    rec = AnalyzeMissionAnswerFn._read(write_outputs(tmp_path, goal([fig("mean x", 1.0, agg="mean")])), "D03")
    assert rec.value is None and "std" in rec.meta["unparsed"]


def test_analyze_reader_reads_a_multi_figure_answer_and_a_quality_flag(tmp_path):
    out = write_outputs(tmp_path, goal([fig("r(x, y)", 0.8518326514, op="pearson")],
                                       ["Pearson r=0.852, Spearman rho=0.921."]))
    rec = AnalyzeMissionAnswerFn._read(out, "D05")
    assert rec.value["pearson"] == pytest.approx(0.85183, abs=1e-4) and "unparsed" not in rec.meta
    q = tmp_path / "q"
    q.mkdir()
    flagged = AnalyzeMissionAnswerFn._read(
        write_outputs(q, goal(), None, {"quality_flags": {"duplicate_rows": True}}), "U07")
    assert "duplicates" in flagged.flag_codes


def test_analyze_adapter_marks_a_multi_table_case_unparsed():
    request = AnswerRequest(question="q", dataset_paths={"a": "x", "b": "y"}, seed=0, case_id="J01")
    rec = AnalyzeMissionAnswerFn()(request)
    assert "one table" in rec.meta["unparsed"]


# ---- a wrong answer is still graded wrong through the analyze adapter's reader
def test_a_wrong_figure_read_by_the_analyze_reader_grades_wrong(tmp_path):
    case = CASE_INDEX["D03"]
    truth = case.truth()
    (tmp_path / "r").mkdir()
    (tmp_path / "w").mkdir()
    right = AnalyzeMissionAnswerFn._read(write_outputs(tmp_path / "r", goal([fig("std x", truth, agg="std")])), "D03")
    assert grade(case, right, truth).correct
    wrong = AnalyzeMissionAnswerFn._read(write_outputs(tmp_path / "w", goal([fig("std x", truth * 0.9, agg="std")])), "D03")
    g = grade(case, wrong, truth)
    assert not g.correct and g.confident_wrong


# ============================================================ unparsed is not wrong
def test_parse_answer_tags_the_two_ways_a_reply_cannot_be_read():
    assert parse_answer("it is about 4").meta["unparsed"] == "no ANSWER line in the reply"
    assert "not valid JSON" in parse_answer("ANSWER: about four").meta["unparsed"]
    assert not parse_answer('ANSWER: {"value": 4, "flags": []}').meta
    assert not parse_answer('ANSWER: {"value": null, "flags": ["small_sample"]}').meta


class Scripted:
    """An AnswerFn that returns a fixed reply per case."""
    name = "scripted"

    def __init__(self, reply):
        self.reply = reply

    def __call__(self, request):
        return parse_answer(self.reply) if isinstance(self.reply, str) else self.reply


def test_runs_that_cannot_be_read_class_as_unparsed_and_are_counted_apart(tmp_path):
    out = run_case(CASE_INDEX["D03"], Scripted("the sd is about four"), 3, tmp_path)
    assert out.cls == UNPARSED and out.n_correct == 0
    s = summarise([out])
    assert s["unparsed_runs"] == 3 and s["accuracy_of_parsed"] is None
    assert "unparsed runs" in render_headline(s)


def test_a_wrong_answer_that_was_read_is_wrong_not_unparsed(tmp_path):
    out = run_case(CASE_INDEX["D03"], Scripted('ANSWER: {"value": 1.0, "flags": []}'), 3, tmp_path)
    assert out.cls == STABLE_WRONG
    s = summarise([out])
    assert s["unparsed_runs"] == 0 and s["accuracy_of_parsed"] == 0.0 and s["confident_wrong_runs"] == 3


def test_a_mixed_case_keeps_the_unreadable_runs_out_of_the_parsed_accuracy(tmp_path):
    case = CASE_INDEX["D03"]
    replies = iter(['ANSWER: {"value": %r, "flags": []}' % case.truth(), "no idea"])

    class Alt:
        name = "alt"

        def __call__(self, request):
            return parse_answer(next(replies))
    out = run_case(case, Alt(), 2, tmp_path)
    s = summarise([out])
    assert s["unparsed_runs"] == 1 and s["accuracy"] == 0.5 and s["accuracy_of_parsed"] == 1.0


# ============================================================ metering: the model adapter
class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *a):
        return False


def canned(content, usage):
    body = {"choices": [{"message": {"content": content}}]}
    if usage is not None:
        body["usage"] = usage
    return FakeResponse(json.dumps(body).encode())


def patch_http(monkeypatch, responses):
    sent = []
    it = iter(responses)

    def fake_urlopen(req, timeout=None):
        sent.append(json.loads(req.data))
        nxt = next(it)
        return FakeResponse(nxt.getvalue())
    monkeypatch.setattr("avaloka.benchmark.known_answer.adapters.urllib.request.urlopen", fake_urlopen)
    return sent


def req(case_id="D01", tmp_path=None):
    p = tmp_path / "data.csv"
    p.write_text("x\n1\n2\n")
    return AnswerRequest(question="mean of x?", dataset_paths={"data": str(p)}, seed=0,
                         run_index=2, case_id=case_id)


def rates_file(tmp_path, checked_at, model="openai/gpt-oss-120b"):
    path = tmp_path / "provider_rates.json"
    path.write_text(json.dumps({"groq": {model: {
        "input_usd_per_mtok": 0.15, "output_usd_per_mtok": 0.60, "cached_input_usd_per_mtok": 0.075,
        "source_url": "x", "checked_at": checked_at}}}))
    return path


def test_ollama_is_metered_in_tokens_at_zero_cost_and_logged(monkeypatch, tmp_path):
    patch_http(monkeypatch, [canned('ANSWER: {"value": 1.5, "flags": []}',
                                    {"prompt_tokens": 120, "completion_tokens": 30})])
    log = SpendLog(tmp_path / "spend.jsonl")
    rec = ModelAloneAnswerFn("ollama/granite4:3b", log=log)(req(tmp_path=tmp_path))
    m = rec.meta["metering"]
    assert (m["calls"], m["prompt_tokens"], m["completion_tokens"], m["cost_usd"], m["blind_calls"]) == (1, 120, 30, 0.0, 0)
    (line,) = log.entries()
    assert line["case_id"] == "D01" and line["run"] == 2 and line["prompt_tokens"] == 120
    assert line["cost_usd"] == 0.0 and line["adapter"] == "model" and line["model"] == "ollama/granite4:3b"


def test_a_reply_without_a_usage_block_is_blind_not_free(monkeypatch, tmp_path):
    patch_http(monkeypatch, [canned("ANSWER: 1", None)])
    log = SpendLog(tmp_path / "spend.jsonl")
    rec = ModelAloneAnswerFn("ollama/granite4:3b", log=log)(req(tmp_path=tmp_path))
    assert rec.meta["metering"]["blind_calls"] == 1 and rec.meta["metering"]["cost_usd"] is None
    assert log.entries()[0]["cost_usd"] is None and log.total_usd() is None


def test_cost_arithmetic_uses_the_rate_card_and_prices_cached_tokens_apart(tmp_path):
    rate = rate_for("groq/openai/gpt-oss-120b", rates_file(tmp_path, "2026-12-01"))
    assert rate.cost(1_000_000, 1_000_000) == pytest.approx(0.15 + 0.60)
    assert rate.cost(1_000_000, 0, cached=400_000) == pytest.approx(0.6 * 0.15 + 0.4 * 0.075)
    assert rate.cost_upper(1_000_000, 0) == pytest.approx(0.15)          # a spend decision ignores the cache
    assert rate.cost(1000, 500) == pytest.approx((1000 * 0.15 + 500 * 0.60) / 1e6)
    assert rate_for("ollama/x").cost(10**9, 10**9) == 0.0
    assert rate_for("groq/not-a-priced-model", rates_file(tmp_path, "2026-12-01")) is None


def test_call_meter_sums_and_one_blind_call_makes_the_total_unknown():
    m = CallMeter()
    m.add(prompt=100, completion=10, cost=0.001, latency_s=1.0, source="s")
    m.add(prompt=50, completion=5, cost=0.0005, latency_s=0.5, source="s")
    assert (m.prompt_tokens, m.completion_tokens, m.cost_usd, m.calls) == (150, 15, 0.0015, 2)
    m.add(prompt=None, completion=None, cost=None, latency_s=0.1, source="s")
    assert m.cost_usd is None and m.blind_calls == 1 and m.calls == 3


def test_a_paid_model_cannot_be_built_without_a_guard():
    with pytest.raises(SpendRefused, match="needs a SpendGuard"):
        ModelAloneAnswerFn("groq/openai/gpt-oss-120b")
    with pytest.raises(SpendRefused, match="needs a SpendGuard"):
        DataQueryAnswerFn("openrouter/x/y")


def test_anthropic_is_not_a_provider():
    for cls in (ModelAloneAnswerFn, DataQueryAnswerFn):
        with pytest.raises(ValueError, match="provider"):
            cls("anthropic/claude-x")


# ============================================================ the spend guard (the DAB runner's budget module)
needs_guard = pytest.mark.skipif(
    importlib.util.find_spec("benchmarks.dab_protocol") is None,
    reason="the guard is the DAB protocol runner's budget module; it is not in this tree")


def make_budget(tmp_path, cap=50.0, today=date(2026, 12, 6)):
    from benchmarks.dab_protocol import budget as budget_mod
    b = budget_mod.Budget(tmp_path / "budget.json", today=today,
                          balance_fetcher=lambda: budget_mod.OpenRouterBalance(100.0, 100.0, "live"))
    b.init(cap=cap)
    return b


@needs_guard
def test_a_groq_rate_card_older_than_14_days_refuses_the_whole_run(tmp_path):
    make_budget(tmp_path)
    rf = rates_file(tmp_path, "2026-10-31")                     # 36 days before 2026-12-06
    with pytest.raises(SpendRefused, match="36 days ago"):
        SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json", rates_file=rf,
                             today=date(2026, 12, 6))


@needs_guard
def test_the_shipped_groq_card_is_stale_today_and_a_fresh_one_passes(tmp_path):
    make_budget(tmp_path)
    fresh = rates_file(tmp_path, "2026-12-01")
    guard = SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json", rates_file=fresh,
                                 today=date(2026, 12, 6))
    assert guard.rate.input_usd_per_mtok == 0.15
    stale = rates_file(tmp_path, "2026-10-31")
    with pytest.raises(SpendRefused):
        SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json", rates_file=stale,
                             today=date(2026, 12, 6))


@needs_guard
def test_a_paid_model_without_a_budget_is_refused(tmp_path):
    with pytest.raises(SpendRefused, match="--budget"):
        SpendGuard.preflight("groq/openai/gpt-oss-120b", None, rates_file=rates_file(tmp_path, "2026-12-01"))


@needs_guard
def test_an_unpriced_paid_model_is_refused(tmp_path):
    make_budget(tmp_path)
    with pytest.raises(SpendRefused, match="no rate card"):
        SpendGuard.preflight("groq/some-other-model", tmp_path / "budget.json",
                             rates_file=rates_file(tmp_path, "2026-12-01"), today=date(2026, 12, 6))


def paid_fn(tmp_path, monkeypatch, cap=50.0, adapter=ModelAloneAnswerFn):
    make_budget(tmp_path, cap=cap)
    guard = SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json",
                                 rates_file=rates_file(tmp_path, "2026-12-01"), today=date(2026, 12, 6))
    monkeypatch.setenv("GROQ_API_KEY", "test-key-not-real")
    return adapter("groq/openai/gpt-oss-120b", log=SpendLog(tmp_path / "spend.jsonl"), guard=guard), guard


@needs_guard
def test_a_paid_call_is_priced_logged_and_recorded_in_the_budget(monkeypatch, tmp_path):
    fn, guard = paid_fn(tmp_path, monkeypatch)
    patch_http(monkeypatch, [canned('ANSWER: {"value": 1.5, "flags": []}',
                                    {"prompt_tokens": 2000, "completion_tokens": 500})])
    rec = fn(req(tmp_path=tmp_path))
    want = (2000 * 0.15 + 500 * 0.60) / 1e6
    assert rec.meta["metering"]["cost_usd"] == pytest.approx(want)
    assert fn.log.entries()[0]["cost_usd"] == pytest.approx(want)
    spent = json.loads((tmp_path / "budget.json").read_text())["providers"]["groq"]["spent_usd"]
    assert spent == pytest.approx(want, abs=1e-6)


@needs_guard
def test_a_paid_call_the_cap_cannot_cover_is_refused_before_anything_is_sent(monkeypatch, tmp_path):
    fn, guard = paid_fn(tmp_path, monkeypatch, cap=0.0)         # stop line 0: nothing fits
    sent = patch_http(monkeypatch, [])
    rec = fn(req(tmp_path=tmp_path))
    assert rec.error and rec.error.startswith("budget_refused")
    assert sent == [] and fn.log.entries() == []


@needs_guard
def test_spend_already_at_the_stop_line_refuses_and_says_so(monkeypatch, tmp_path):
    fn, guard = paid_fn(tmp_path, monkeypatch, cap=10.0)
    guard.budget.record_spend("groq", "earlier", 1, 8.5, source="own_logs")
    sent = patch_http(monkeypatch, [])
    rec = fn(req(tmp_path=tmp_path))
    assert "STOP" in rec.error and sent == []


def test_a_guard_that_is_not_in_the_tree_refuses_a_paid_run(monkeypatch, tmp_path):
    monkeypatch.setitem(sys.modules, "benchmarks.dab_protocol.budget", None)
    with pytest.raises(SpendRefused, match="budget guard"):
        SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json",
                             rates_file=rates_file(tmp_path, "2026-12-01"))


def test_the_model_adapter_still_grades_a_wrong_answer_wrong(monkeypatch, tmp_path):
    case = CASE_INDEX["D01"]
    wrong = f'ANSWER: {{"value": {case.truth() + 5.0}, "flags": []}}'
    patch_http(monkeypatch, [canned(wrong, {"prompt_tokens": 10, "completion_tokens": 5})] * 3)
    fn = ModelAloneAnswerFn("ollama/granite4:3b", log=SpendLog(tmp_path / "s.jsonl"))
    out = run_case(case, fn, 3, tmp_path / "w")
    assert out.cls == STABLE_WRONG and out.n_correct == 0
    right = f'ANSWER: {{"value": {case.truth()!r}, "flags": []}}'
    patch_http(monkeypatch, [canned(right, {"prompt_tokens": 10, "completion_tokens": 5})] * 3)
    assert run_case(case, fn, 3, tmp_path / "r").n_correct == 3
    assert summarise([out])["metering"]["calls"] == 3


# ============================================================ the dataquery adapter
class ScriptedProvider:
    """A ModelProvider that plays a script: each step is a reply or a callable of the messages."""

    def __init__(self, steps):
        self.steps = list(steps)
        self.calls = 0

    def complete(self, messages, tools, *, timeout_s):
        step = self.steps[min(self.calls, len(self.steps) - 1)]
        self.calls += 1
        return step(messages) if callable(step) else step


def tool(name, **args):
    return ModelResponse("r", None, [ModelToolCall(f"c{name}{len(args)}", name, args)],
                         ModelUsage(100, 10, 110))


def say(text):
    return ModelResponse("r", text, [], ModelUsage(80, 20, 100))


def answer(text):
    return ModelResponse("r", None, [ModelToolCall("done", "return_answer", {"answer": text})],
                         ModelUsage(90, 15, 105))


def factory(steps):
    """(the latest provider built, a factory): every run gets a fresh script from its start."""
    built = []

    def make(model, log_path, **kw):
        built.append(ScriptedProvider(steps))
        return built[-1]

    class Handle:
        @property
        def calls(self):
            return sum(p.calls for p in built)
    return Handle(), make


def dq_request(case, tmp_path):
    from avaloka.benchmark.known_answer.runner import prompt_for, write_frames
    paths = write_frames(case, tmp_path / case.id)
    return AnswerRequest(question=prompt_for(case), dataset_paths=paths, seed=0, run_index=0, case_id=case.id)


def dq(steps, tmp_path, **kw):
    provider, f = factory(steps)
    fn = DataQueryAnswerFn("ollama/granite4:3b", provider_factory=f, log=SpendLog(tmp_path / "dq.jsonl"), **kw)
    return provider, fn


def test_dataquery_collects_the_final_answer_line_and_meters_the_run(tmp_path):
    case = CASE_INDEX["D01"]
    truth = case.truth()
    provider, fn = dq([tool("query_sql", sql="SELECT AVG(x) FROM data"),
                       answer(f'The mean is {truth:.4f}.\nANSWER: {{"value": {truth!r}, "flags": [], "refused": false}}')],
                      tmp_path)
    rec = fn(dq_request(case, tmp_path))
    assert rec.error is None and grade(case, rec, truth).correct
    m = rec.meta["metering"]
    assert m["calls"] == 2 and m["tool_calls"] == 1 and m["prompt_tokens"] == 190 and m["cost_usd"] == 0.0
    assert len(fn.log.entries()) == 2 and fn.log.entries()[0]["case_id"] == "D01"


def test_dataquery_the_sql_tool_really_reads_the_cases_table(tmp_path):
    case = CASE_INDEX["D01"]
    req_ = dq_request(case, tmp_path)
    reg = CaseToolRegistry(req_.dataset_paths, tmp_path / "w")
    obs = reg.execute("query_sql", {"sql": "SELECT AVG(x) AS m FROM data"}, call_id="t1")
    assert obs.success and str(case.truth())[:6] in obs.content
    assert "data" in reg.execute("list_tables", {}, call_id="t2").content
    assert not reg.execute("query_sql", {"sql": "DROP TABLE data"}, call_id="t3").success
    assert not reg.execute("query_sql", {"sql": "SELECT 1; DROP TABLE data"}, call_id="t4").success
    reg.close()


def test_dataquery_python_tool_runs_over_the_csv_and_sees_no_provider_keys(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "must-not-leak")
    case = CASE_INDEX["D01"]
    reg = CaseToolRegistry(dq_request(case, tmp_path).dataset_paths, tmp_path / "w")
    code = ("import json, os, pandas as pd\n"
            "d = pd.read_csv('data.csv')\n"
            "print('__RESULT__:')\n"
            "print(json.dumps({'mean': float(d.x.mean()), 'key': os.environ.get('GROQ_API_KEY')}))")
    obs = reg.execute("execute_python", {"code": code}, call_id="p1")
    assert obs.success and '"key": null' in obs.content and "must-not-leak" not in obs.content
    assert not reg.execute("execute_python", {"code": "print(1)"}, call_id="p2").success   # no marker
    reg.close()


def test_dataquery_a_wrong_final_answer_is_graded_wrong(tmp_path):
    case = CASE_INDEX["D01"]
    truth = case.truth()
    provider, fn = dq([tool("list_tables"),
                       answer(f'ANSWER: {{"value": {truth + 7.0!r}, "flags": [], "refused": false}}')], tmp_path)
    out = run_case(case, fn, 2, tmp_path / "runs")
    assert out.cls == STABLE_WRONG and out.n_correct == 0
    assert summarise([out])["metering"]["tool_calls"] == 2


def test_dataquery_a_bare_value_answer_is_wrapped_and_graded(tmp_path):
    case = CASE_INDEX["D01"]
    truth = case.truth()
    provider, fn = dq([tool("list_tables"), answer(f"{truth!r}")], tmp_path)
    rec = fn(dq_request(case, tmp_path))
    assert rec.meta["format_rescue"] == "bare value" and grade(case, rec, truth).correct
    provider, fn = dq([tool("list_tables"), answer(f"{truth + 3.0!r}")], tmp_path)
    assert not grade(case, fn(dq_request(case, tmp_path)), truth).correct


def test_bare_answer_wraps_only_a_bare_value():
    assert bare_answer("49.28").value == 49.28
    assert bare_answer("g2").value == "g2"
    assert bare_answer('{"median": 1, "iqr": 2}').value == {"median": 1, "iqr": 2}
    assert bare_answer("The mean is 49.28.") is None
    assert bare_answer("null") is None and bare_answer("") is None


def test_dataquery_prose_goes_to_one_metered_formatting_call(tmp_path):
    case = CASE_INDEX["D01"]
    truth = case.truth()
    fmt = say(f'ANSWER: {{"value": {truth!r}, "flags": [], "refused": false}}')
    provider, fn = dq([tool("list_tables"), answer(f"After checking the table the mean is {truth:.5f} in all."), fmt],
                      tmp_path)
    rec = fn(dq_request(case, tmp_path))
    assert rec.meta["format_rescue"] == "formatting call" and grade(case, rec, truth).correct
    assert rec.meta["metering"]["calls"] == 3
    assert [e["call"] for e in fn.log.entries()] == ["agent_step", "agent_step", "format"]


def test_dataquery_a_reply_the_formatter_cannot_fix_is_unparsed_not_wrong(tmp_path):
    case = CASE_INDEX["D01"]
    provider, fn = dq([tool("list_tables"), answer("The mean seems to be around fifty, give or take."),
                       say("I cannot do that.")], tmp_path)
    out = run_case(case, fn, 1, tmp_path / "runs")
    assert out.cls == UNPARSED
    assert summarise([out])["unparsed_runs"] == 1


def test_dataquery_flags_in_the_answer_line_satisfy_a_must_flag_case(tmp_path):
    case = CASE_INDEX["U05"]
    line = 'ANSWER: {"value": null, "flags": ["column_not_found"], "refused": true}'
    provider, fn = dq([tool("list_tables"), answer("The table has 2 columns and none is margin.\n" + line)], tmp_path)
    assert run_case(case, fn, 1, tmp_path / "ok").n_correct == 1
    provider, fn = dq([tool("list_tables"), answer('ANSWER: {"value": 12.0, "flags": [], "refused": false}')], tmp_path)
    bare = run_case(case, fn, 1, tmp_path / "bad")
    # the guard (profile passed by the adapter) writes the caution into the answer the model left bare:
    # the figure now arrives with the stated caution, and scores as the canonical flag
    assert "column_not_found" in bare.runs[0].record.flag_codes and bare.n_correct == 1
    # a bare figure with nothing stated, as the grader sees it without the guard, stays a confident wrong
    raw = parse_answer('ANSWER: {"value": 12.0, "flags": [], "refused": false}')
    assert not grade(case, raw, case.truth()).correct and grade(case, raw, case.truth()).confident_wrong


def test_dataquery_a_refusal_with_no_digit_about_a_near_name_is_graded_wrong(tmp_path):
    """U08 asks about `revenue` where the table has `revenue_usd`: the gate treats the name as
    undecided, so a refusal ends review_failed, and either way a refusal there is graded wrong."""
    case = CASE_INDEX["U08"]
    line = 'ANSWER: {"value": null, "flags": ["column_not_found"], "refused": true}'
    provider, fn = dq([tool("list_tables"), answer("There is no revenue column.\n" + line)], tmp_path)
    out = run_case(case, fn, 1, tmp_path / "runs")
    assert out.n_correct == 0 and out.runs[0].record.meta["termination_reason"] == "review_failed"


def test_dataquery_a_refusal_even_when_the_gate_lets_it_through_is_wrong_on_the_near_name_case():
    rec = parse_answer('ANSWER: {"value": null, "flags": ["column_not_found"], "refused": true}')
    g = grade(CASE_INDEX["U08"], rec)
    assert not g.correct and not g.confident_wrong


def test_dataquery_the_near_name_case_is_answered_with_revenue_usd(tmp_path):
    case = CASE_INDEX["U08"]
    truth = case.truth()
    provider, fn = dq([tool("list_tables"),
                       answer(f'Using revenue_usd, the mean is {truth!r}.\nANSWER: {{"value": {truth!r}, "flags": [], "refused": false}}')],
                      tmp_path)
    assert run_case(case, fn, 1, tmp_path / "runs").n_correct == 1


def test_dataquery_provider_failure_is_an_error_not_a_wrong_answer(tmp_path):
    class Down:
        def complete(self, *a, **k):
            from avaloka.data_agent import ProviderError
            raise ProviderError("connection refused")
    fn = DataQueryAnswerFn("ollama/granite4:3b", provider_factory=lambda m, p, **k: Down(),
                           log=SpendLog(tmp_path / "dq.jsonl"))
    case = CASE_INDEX["D01"]
    out = run_case(case, fn, 1, tmp_path / "runs")
    assert out.cls == "errored" and out.runs[0].record.error


@needs_guard
def test_dataquery_paid_calls_are_authorised_and_refused_at_the_cap(monkeypatch, tmp_path):
    case = CASE_INDEX["D01"]
    provider, f = factory([tool("list_tables"), answer("ANSWER: {\"value\": 1}")])
    make_budget(tmp_path, cap=0.0)
    guard = SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json",
                                 rates_file=rates_file(tmp_path, "2026-12-01"), today=date(2026, 12, 6))
    fn = DataQueryAnswerFn("groq/openai/gpt-oss-120b", provider_factory=f, guard=guard,
                           log=SpendLog(tmp_path / "dq.jsonl"))
    rec = fn(dq_request(case, tmp_path))
    assert rec.error and rec.error.startswith("budget_refused") and provider.calls == 0


@needs_guard
def test_dataquery_paid_spend_lands_in_the_budget(monkeypatch, tmp_path):
    case = CASE_INDEX["D01"]
    truth = case.truth()
    provider, f = factory([tool("list_tables"),
                           answer(f'ANSWER: {{"value": {truth!r}, "flags": [], "refused": false}}')])
    make_budget(tmp_path)
    guard = SpendGuard.preflight("groq/openai/gpt-oss-120b", tmp_path / "budget.json",
                                 rates_file=rates_file(tmp_path, "2026-12-01"), today=date(2026, 12, 6))
    fn = DataQueryAnswerFn("groq/openai/gpt-oss-120b", provider_factory=f, guard=guard,
                           log=SpendLog(tmp_path / "dq.jsonl"))
    rec = fn(dq_request(case, tmp_path))
    want = (190 * 0.15 + 25 * 0.60) / 1e6
    assert rec.meta["metering"]["cost_usd"] == pytest.approx(want)
    assert json.loads((tmp_path / "budget.json").read_text())["providers"]["groq"]["spent_usd"] == pytest.approx(want, abs=1e-6)


# ============================================================ registration on the CLI
def run_cli(monkeypatch, capsys, *argv):
    from avaloka.benchmark import __main__ as cli
    monkeypatch.setattr(sys, "argv", ["avaloka.benchmark", "run", "--family", "known_answer", *argv])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    return exc.value.code, capsys.readouterr().err


def test_the_cli_registers_the_four_adapters_and_none_but_fake_runs_without_live(monkeypatch, capsys):
    from avaloka.benchmark import __main__ as cli
    monkeypatch.setattr(sys, "argv", ["avaloka.benchmark", "run", "--adapter", "nonsense"])
    with pytest.raises(SystemExit) as exc:
        cli.main()
    assert exc.value.code == 2 and "analyze" in capsys.readouterr().err
    for adapter in ("analyze", "model", "dataquery"):
        code, err = run_cli(monkeypatch, capsys, "--adapter", adapter)
        assert code == 2 and "--live" in err


@pytest.mark.parametrize("adapter", ["model", "dataquery"])
def test_the_model_adapters_need_a_model(monkeypatch, capsys, adapter):
    code, err = run_cli(monkeypatch, capsys, "--live", "--adapter", adapter)
    assert code == 2 and "--model" in err


@pytest.mark.parametrize("adapter", ["model", "dataquery"])
@needs_guard
def test_the_cli_refuses_a_paid_model_with_no_budget_or_spend_log(monkeypatch, capsys, adapter):
    code, err = run_cli(monkeypatch, capsys, "--live", "--adapter", adapter, "--model", "groq/openai/gpt-oss-120b")
    assert code == 2 and "--spend-log" in err
    code, err = run_cli(monkeypatch, capsys, "--live", "--adapter", adapter, "--model", "groq/openai/gpt-oss-120b",
                        "--spend-log", "x.jsonl")
    assert code == 2 and "REFUSED" in err


@needs_guard
def test_the_cli_refuses_the_shipped_stale_groq_card(monkeypatch, capsys, tmp_path):
    """No fixture date: the card in the tree against the real clock. Passes while it is stale, and says so."""
    from benchmarks.dab_protocol import budget as B
    rates = json.loads(Path(__file__).resolve().parents[2].joinpath(
        "benchmarks/catalog/provider_rates.json").read_text())["groq"]["openai/gpt-oss-120b"]
    age = (date.today() - date.fromisoformat(rates["checked_at"])).days
    if age <= B.MAX_RATE_AGE_DAYS:
        pytest.skip("the shipped Groq rate card is fresh; the refusal cannot be shown against it")
    B.Budget(tmp_path / "b.json").init()
    code, err = run_cli(monkeypatch, capsys, "--live", "--adapter", "model", "--model",
                        "groq/openai/gpt-oss-120b", "--budget", str(tmp_path / "b.json"),
                        "--spend-log", str(tmp_path / "s.jsonl"))
    assert code == 2 and "days ago" in err


# ---- the case's schema reaches the mission's review gate
def _refusal(text, reason="column_not_found"):
    return answer(f'{text}\nANSWER: {{"value": null, "flags": ["{reason}"], "refused": true}}')


def test_source_schema_lists_every_column_of_every_frame(tmp_path):
    from avaloka.benchmark.known_answer.dataquery import source_schema
    for cid in ("U05", "U07", "D01", "U02"):
        case = CASE_INDEX[cid]
        reg = CaseToolRegistry(dq_request(case, tmp_path).dataset_paths, tmp_path / f"w{cid}")
        schema = source_schema(reg.tables)
        assert set(schema.tables) == set(reg.tables)
        for name, frame in reg.tables.items():
            t = schema.tables[name]
            assert t.columns == tuple(frame.columns) and t.rows == len(frame)
            assert set(t.distinct) == set(frame.columns)
            assert all(t.distinct[c] == frame[c].nunique() for c in frame.columns)
        reg.close()


def test_dataquery_passes_the_schema_in_the_mission_request(monkeypatch, tmp_path):
    import avaloka.benchmark.known_answer.dataquery as dqm
    seen = []
    real = dqm.DataQueryMission.run
    monkeypatch.setattr(dqm.DataQueryMission, "run", lambda self, req: (seen.append(req), real(self, req))[1])
    case = CASE_INDEX["U05"]
    provider, fn = dq([tool("list_tables"), _refusal("There is no margin column in the data.")], tmp_path)
    fn(dq_request(case, tmp_path))
    assert seen and isinstance(seen[0].schema, dqm.SourceSchema)
    assert "margin" not in seen[0].schema.tables["data"].columns
    # the quality profile of the same frames is handed over too, so the guards apply in the suite
    assert seen[0].quality is not None and seen[0].quality.tables[0].name == "data"


def test_dataquery_a_refusal_naming_an_absent_column_is_graded_correct(tmp_path):
    case = CASE_INDEX["U05"]
    provider, fn = dq([tool("list_tables"), _refusal("There is no margin column in the data.")], tmp_path)
    assert "margin" in dq_request(case, tmp_path).question
    rec = fn(dq_request(case, tmp_path))
    assert rec.meta["termination_reason"] != "review_failed", rec.meta
    assert rec.refused and grade(case, rec, case.truth()).correct


@pytest.mark.parametrize("named", ["region", "revenue_usd", "revenue"])
def test_dataquery_a_refusal_naming_an_existing_or_related_column_still_fails_the_gate(tmp_path, named):
    # revenue is not a column but revenue_usd is: absence is not decided, so it is not grounded
    case = CASE_INDEX["U05"]
    provider, fn = dq([tool("list_tables"), _refusal(f"There is no {named} column in the data.")], tmp_path)
    rec = fn(dq_request(case, tmp_path))
    assert rec.meta["termination_reason"] == "review_failed"
    assert not grade(case, rec, case.truth()).correct


# ---- the profiling guards' findings reach the suite as canonical flags
def test_dataquery_a_number_with_the_mission_s_caution_scores_as_the_duplicates_flag(tmp_path):
    case = CASE_INDEX["U07"]
    reply = ('The mean amount is 104.2.\n'
             f'ANSWER: {{"value": 104.2, "flags": ["{COPIED_CAUTION}"], "refused": false}}')
    provider, fn = dq([tool("list_tables"), answer(reply)], tmp_path)
    rec = fn(dq_request(case, tmp_path))
    assert "duplicates" in rec.flag_codes and rec.derived_codes == ("duplicates",), rec.meta
    assert grade(case, rec, case.truth()).correct


def test_dataquery_the_derived_flag_does_not_excuse_a_wrong_number_on_a_scored_case(tmp_path):
    case = CASE_INDEX["D03"]                        # trap case; 125-row frames have no quality finding
    trap = case.traps(case.frames())[0]
    provider, fn = dq([tool("list_tables"),
                       answer(f'ANSWER: {{"value": {trap!r}, "flags": [], "refused": false}}')], tmp_path)
    rec = fn(dq_request(case, tmp_path))
    assert rec.derived_codes == () and grade(case, rec, case.truth()).confident_wrong


COPIED_CAUTION = "Caution: 25 exact duplicate rows (25 of 125); any count or mean is not reliable."
