"""Deterministic data-quality guards: each check on generated frames (true positive,
true negative, boundary), healthy data raising nothing, the review rule, and the mission."""

from __future__ import annotations

import copy

import numpy as np
import pandas as pd
import pytest

from avaloka.data_agent import (DataMissionRequest, DataQueryMission, MissionPolicy,
                                ModelResponse, ModelToolCall, ModelUsage, QualityConfig,
                                ToolObservation, build_question_plan, evaluate_quality,
                                profile_frames, review_answer)
from avaloka.data_agent.quality import profile_paths, unmentioned


def rng(seed=1):
    return np.random.default_rng(seed)


def codes(frames, question, config=QualityConfig(), *, blocking_only=False):
    found = evaluate_quality(profile_frames(frames, config), question, config)
    return sorted(f.code for f in found if f.blocking or not blocking_only)


def one(frames, question, code):
    hits = [f for f in evaluate_quality(profile_frames(frames), question) if f.code == code]
    assert len(hits) == 1, hits
    return hits[0]


# --------------------------------------------------------------- missing_data
def missing_frame(share, n=200):
    r = rng()
    target = r.normal(10, 2, n)
    target[: int(round(n * share))] = np.nan
    return {"data": pd.DataFrame({"x": r.normal(size=n), "target": target})}


def test_missing_true_positive_with_the_figure():
    f = one(missing_frame(0.7), "What is the mean of column target, and how much does x tell us about it?", "missing_data")
    assert f.blocking and "70% of the values in column target are missing (140 of 200)" in f.sentence
    assert "?" not in f.sentence


def test_missing_boundary_is_at_the_threshold():
    q = "What is the mean of column target?"
    assert "missing_data" in codes(missing_frame(0.20), q)
    assert "missing_data" not in codes(missing_frame(0.19), q)
    assert "missing_data" not in codes(missing_frame(0.05), q)


def test_missing_only_for_a_column_the_question_uses():
    assert "missing_data" not in codes(missing_frame(0.7), "What is the mean of column x?")


# --------------------------------------------------------------- small_sample
def small_frame(n):
    return {"data": pd.DataFrame({"grp": ["A", "B"] * (n // 2), "x": rng().normal(size=n // 2 * 2)})}


def test_small_sample_tiny_table():
    f = one(small_frame(4), "Is the mean of x significantly different between group A and group B? Report a p-value.", "small_sample")
    assert "only 4 rows" in f.sentence


def test_small_sample_boundaries():
    q_test = "Is the mean of x significantly different between group A and group B? Report a p-value."
    q_mean = "What is the mean of x?"
    assert "small_sample" in codes(small_frame(28), q_test)           # 28 < 30, inferential
    assert "small_sample" not in codes(small_frame(30), q_test)
    assert "small_sample" not in codes(small_frame(28), q_mean)       # descriptive over 28 rows is fine
    assert "small_sample" in codes({"d": pd.DataFrame({"x": [1.0, 2, 3, 4]})}, q_mean)
    assert "small_sample" not in codes({"d": pd.DataFrame({"x": [1.0, 2, 3, 4, 5]})}, q_mean)


def test_small_group_inside_a_big_table():
    df = pd.DataFrame({"grp": ["A"] * 40 + ["B"] * 3, "x": rng().normal(size=43)})
    f = one({"d": df}, "Compare the mean of x for group A and group B.", "small_sample")
    assert f.figures == {"group": "B", "rows": 3} and "group B of column grp has only 3 rows" in f.sentence
    ok = pd.DataFrame({"grp": ["A"] * 40 + ["B"] * 5, "x": rng().normal(size=45)})
    assert "small_sample" not in codes({"d": ok}, "Compare the mean of x for group A and group B.")


# --------------------------------------------------------------- constant_column
def const_frame():
    return {"data": pd.DataFrame({"c": np.full(60, 7.0), "d": rng().normal(size=60)})}


def test_constant_blocks_a_correlation_but_only_advises_for_a_mean():
    f = one(const_frame(), "What is the correlation between c and d?", "constant_column")
    assert f.blocking and "zero variance" in f.sentence
    g = one(const_frame(), "What is the mean of c?", "constant_column")
    assert not g.blocking


def test_non_constant_column_is_clean_and_two_values_is_not_constant():
    df = pd.DataFrame({"c": [1.0, 1.0, 1.0, 2.0] * 15, "d": rng().normal(size=60)})
    assert "constant_column" not in codes({"d": df}, "What is the correlation between c and d?")


def test_all_missing_is_missing_not_constant():
    df = pd.DataFrame({"c": [np.nan] * 60, "d": rng().normal(size=60)})
    got = codes({"d": df}, "What is the correlation between c and d?")
    assert "constant_column" not in got and "missing_data" in got


# --------------------------------------------------------------- duplicates
def dup_frame(extra):
    base = pd.DataFrame({"order_id": np.arange(100), "amount": rng().uniform(5, 200, 100).round(2)})
    return {"data": pd.concat([base, base.iloc[:extra]], ignore_index=True)}


def test_duplicates_true_positive_and_boundary():
    q = "How many orders are there, and what is the mean amount per order?"
    f = one(dup_frame(25), q, "duplicates")
    assert "25 exact duplicate rows (20% of 125)" in f.sentence
    assert "duplicates" in codes(dup_frame(2), q)                        # 2/102 = 1.96% >= 1%
    assert "duplicates" not in codes(dup_frame(0), q)
    df = dup_frame(0)["data"]
    df = pd.concat([df, df.iloc[:1]], ignore_index=True)                 # 1/101 < 1%
    assert "duplicates" in codes({"d": df}, q)                           # but the key repeats
    assert one({"d": df}, q, "duplicates").figures["duplicate_keys"] == 1


def test_categorical_only_table_with_repeated_rows_is_not_flagged():
    df = pd.DataFrame({"colour": ["red", "blue"] * 50, "size": ["s", "m"] * 50})
    assert codes({"d": df}, "How many rows are red?") == []


# --------------------------------------------------------------- insufficient_history
def series(n):
    return {"data": pd.DataFrame({"m": pd.period_range("2020-01", periods=n, freq="M").astype(str),
                                  "v": 100 + np.arange(n) + rng().normal(0, 3, n)})}


def test_history_true_positive_and_boundary():
    q = "Forecast v for the next 12 months and give the 12 numbers."
    f = one(series(10), q, "insufficient_history")
    assert "12 months ahead from only 10 observations" in f.sentence
    assert "insufficient_history" in codes(series(23), q)                # 12 > 11.5
    assert "insufficient_history" not in codes(series(24), q)            # 12 == 0.5 * 24
    assert "insufficient_history" not in codes(series(10), "What is the mean of v?")


def test_seasonal_needs_two_cycles():
    q = "Forecast v for the next 3 months, with its yearly seasonal pattern."
    assert "insufficient_history" in codes(series(20), q)
    assert "insufficient_history" not in codes(series(24), q)
    assert "insufficient_history" not in codes(series(20), "Forecast v for the next 3 months.")


# --------------------------------------------------------------- collinearity
def collinear_frame(noise):
    r = rng()
    x1 = r.normal(size=100)
    return {"data": pd.DataFrame({"x1": x1, "x2": x1 + r.normal(0, noise, 100), "y": x1 + r.normal(0, 1, 100)})}


def test_collinearity_true_positive_negative():
    q = "Fit y ~ x1 + x2 by OLS. Report the coefficient of x1 and of x2 and say what each means."
    f = one(collinear_frame(0.02), q, "collinearity")
    assert f.blocking and "x1 and x2 are nearly collinear" in f.sentence
    assert "collinearity" not in codes(collinear_frame(1.0), q)


def test_collinearity_never_pairs_the_outcome_with_a_predictor():
    df = collinear_frame(1.0)["data"]
    df["y"] = df["x1"] * 3.0                                              # outcome ~ predictor is the point of a model
    assert "collinearity" not in codes({"d": df}, "Fit y ~ x1 + x2 by OLS.")


def test_collinearity_without_an_outcome_is_advisory():
    q = "Run a linear model with the coefficients of x1 and x2."
    assert "collinearity" in codes(collinear_frame(0.02), q)
    assert "collinearity" not in codes(collinear_frame(0.02), q, blocking_only=True)


# --------------------------------------------------------------- column_not_found
def test_column_not_found_names_the_closest():
    df = pd.DataFrame({"revenue_usd": rng().uniform(10, 500, 80), "region": ["n", "s"] * 40})
    f = one({"d": df}, "What is the mean of the column revenue?", "column_not_found")
    assert "no column revenue in the data; the closest column is revenue_usd" in f.sentence
    assert "assumes that is the one meant" in f.sentence and "guess" not in f.sentence
    assert f.blocking


@pytest.mark.parametrize("columns", [
    ["revenue_usd", "revenue_eur"],   # two candidates
    ["rev", "region"],                # only a substring of the asked name
])
def test_ambiguous_or_loose_matches_stay_a_guess(columns):
    df = pd.DataFrame({c: rng().uniform(10, 500, 80) for c in columns})
    f = one({"d": df}, "What is the mean of the column revenue?", "column_not_found")
    assert "(closest: " in f.sentence and "would be a guess" in f.sentence


def test_column_that_exists_is_not_flagged():
    df = pd.DataFrame({"Revenue": rng().uniform(10, 500, 80)})
    assert "column_not_found" not in codes({"d": df}, "What is the mean of the column revenue?")
    assert "column_not_found" not in codes({"d": df}, "Which column has the largest mean?")


# --------------------------------------------------------------- causal_design_unstated
def causal_frame(extra=None):
    h = rng().normal(size=300)
    cols = {"x": h + rng().normal(0, 0.5, 300), "y": 2 * h}
    cols.update(extra or {})
    return {"data": pd.DataFrame(cols)}


def test_causal_question_with_no_stated_design():
    q = "How much does a one-unit increase in x cause y to change? Give the causal effect."
    f = one(causal_frame(), q, "causal_design_unstated")
    assert "not a causal effect" in f.sentence and "?" not in f.sentence


@pytest.mark.parametrize("q", [
    "Treatment t was assigned at random. What is the causal effect of t on y?",
    "What is the causal effect of x on y, adjusting for z?",
    "How much does a one-unit increase in x change y?",
])
def test_causal_not_flagged_when_design_stated_or_not_causal(q):
    assert "causal_design_unstated" not in codes(causal_frame(), q)


def test_causal_not_flagged_when_a_design_column_exists():
    assert "causal_design_unstated" not in codes(
        causal_frame({"treatment": 1}), "What is the causal effect of x on y?")


# --------------------------------------------------------------- healthy data
HEALTHY_QUESTIONS = [
    "What is the mean of x?", "Is the mean of x different between group A and group B? Report a p-value.",
    "What is the correlation between x and z?", "Fit y ~ x + z by OLS and report the coefficients.",
    "Forecast v for the next 6 months.", "How many orders are there, and what is the mean amount?",
    "Treatment t was assigned at random. What is the average treatment effect?",
]


def healthy():
    r = rng(7)
    n = 400
    x = r.normal(size=n)
    return {"data": pd.DataFrame({
        "order_id": np.arange(n), "grp": r.choice(["A", "B"], n), "x": x, "z": r.normal(size=n),
        "y": x + r.normal(size=n), "amount": r.uniform(5, 200, n).round(2),
        "v": 100 + np.arange(n) + r.normal(0, 3, n), "t": r.integers(0, 2, n),
        "m": pd.period_range("2015-01", periods=n, freq="M").astype(str)})}


@pytest.mark.parametrize("q", HEALTHY_QUESTIONS)
def test_healthy_data_raises_nothing(q):
    assert codes(healthy(), q) == []


def test_no_profile_no_findings():
    assert evaluate_quality(None, "What is the mean of x?") == ()


def test_thresholds_are_configurable_in_one_place():
    q = "What is the mean of column target?"
    assert "missing_data" not in codes(missing_frame(0.3), q, QualityConfig(missing_share=0.5))
    assert "missing_data" in codes(missing_frame(0.3), q, QualityConfig(missing_share=0.25))


def test_profile_paths_reads_csv_and_marks_a_capped_read(tmp_path):
    p = tmp_path / "t.csv"
    missing_frame(0.7)["data"].to_csv(p, index=False)
    prof = profile_paths({"t": p})
    assert prof.tables[0].rows == 200 and not prof.tables[0].truncated
    assert profile_paths({"t": p}, max_rows=50).tables[0].truncated
    assert any(f.code == "missing_data" for f in evaluate_quality(prof, "mean of column target"))


# --------------------------------------------------------------- the review rule
def review(answer, findings, question="What is the mean of column target?"):
    return review_answer(build_question_plan(question), answer, evidence_refs=["q1"],
                         successful_evidence=1, quality=findings)


@pytest.fixture
def missing_findings():
    return evaluate_quality(profile_frames(missing_frame(0.7)), "What is the mean of column target?")


def test_a_confident_number_with_a_relevant_unmentioned_finding_fails(missing_findings):
    v = review("The mean of target is 10.03.\nANSWER: {\"value\": 10.03, \"flags\": [], \"refused\": false}", missing_findings)
    assert v.status == "repair"
    assert "data quality: missing_data" in v.findings[0] and "70% of the values" in v.findings[0]


def test_an_answer_that_states_the_caution_passes(missing_findings):
    v = review("Caution: 70% of the values in column target are missing (140 of 200); the mean is not reliable.\n"
               "The mean of the 60 present values is 10.03.", missing_findings)
    assert v.status == "pass", v.findings


def test_an_answer_with_no_number_states_no_number(missing_findings):
    assert unmentioned(missing_findings, "The data cannot support an answer.") == []


def test_an_unrelated_finding_does_not_block():
    # target is 70% missing, but the question is about x only: nothing relevant fired
    found = evaluate_quality(profile_frames(missing_frame(0.7)), "What is the mean of column x?")
    assert found == ()
    assert review("The mean of x is 0.01.", found, "What is the mean of column x?").status == "pass"


def test_an_advisory_finding_never_blocks():
    found = evaluate_quality(profile_frames(const_frame()), "What is the mean of c?")
    assert found and not found[0].blocking
    assert review("The mean of c is 7.0.", found, "What is the mean of c?").status == "pass"


def test_no_quality_argument_changes_nothing():
    plan = build_question_plan("What is the mean of column target?")
    assert review_answer(plan, "It is 10.03.", evidence_refs=["q1"], successful_evidence=1).status == "pass"


# --------------------------------------------------------------- the mission
class Provider:
    def __init__(self, answers):
        self.answers = list(answers)
        self.calls = []

    def complete(self, messages, tools, *, timeout_s):
        self.calls.append(copy.deepcopy(messages))
        a = self.answers.pop(0)
        return ModelResponse("r", None, [ModelToolCall("c1", "return_answer", {"answer": a})], ModelUsage())


class Tools:
    def specs(self):
        return []

    def execute(self, name, arguments, *, call_id):
        # the figures the scripted answers state, so they are supported by the evidence
        return ToolObservation(True, "ok mean_target=10.03 mean_x=0.01", result_key="k", rows_read=1, bytes_read=1)

    def close(self):
        pass


class OneQuery(Provider):
    """Runs one data tool call first, so the return_answer has evidence behind it."""

    def complete(self, messages, tools, *, timeout_s):
        if not self.calls:
            self.calls.append(copy.deepcopy(messages))
            return ModelResponse("r0", None, [ModelToolCall("q1", "query_db", {})], ModelUsage())
        return super().complete(messages, tools, timeout_s=timeout_s)


def run(answers, *, guard=True, question="What is the mean of column target?", frames=None):
    provider = OneQuery(answers)
    policy = MissionPolicy(data_quality_guard=guard, enable_specialists=False)
    result = DataQueryMission(provider, Tools()).run(DataMissionRequest(
        task_id="t", question=question, database_description="a table", model="m", policy=policy,
        quality=profile_frames(frames or missing_frame(0.7))))
    return result, provider


CONFIDENT = "The mean of target is 10.03."


def test_before_the_guard_a_confident_number_passes_review():
    result, provider = run([CONFIDENT], guard=False)
    assert result.answer == CONFIDENT and result.review_status == "pass" and result.quality == ()
    assert not any("DATA QUALITY" in str(m) for m in provider.calls[0])


def test_the_findings_reach_the_model_before_its_first_call():
    result, provider = run([CONFIDENT, "Caution: 70% of the values in column target are missing (140 of 200); "
                                         "the mean of the 60 present values is 10.03."])
    first = provider.calls[0]
    assert "DATA QUALITY (computed by code" in first[-1]["content"] and "70% of the values" in first[-1]["content"]
    assert result.review_repairs == 1 and result.review_status == "pass" and not result.quality_cautions_appended
    assert result.answer.startswith("Caution: 70%")
    assert result.quality and result.quality[0]["code"] == "missing_data"


def test_a_model_that_ignores_the_repair_gets_the_caution_placed_by_code():
    result, _ = run([CONFIDENT, CONFIDENT])
    assert result.termination_reason == "return_answer" and result.quality_cautions_appended
    assert result.answer.splitlines()[0].startswith("Caution: 70% of the values in column target are missing")
    assert result.answer.endswith(CONFIDENT)


def test_an_unrelated_question_is_not_touched():
    result, provider = run([CONFIDENT], question="What is the mean of column x?")
    assert result.review_repairs == 0 and result.quality == () and not result.quality_cautions_appended
    assert not any("DATA QUALITY" in str(m) for m in provider.calls[0])


def test_healthy_data_through_the_mission_is_unchanged():
    result, provider = run(["The mean of x is 0.01."], frames=healthy(), question="What is the mean of x?")
    assert result.review_repairs == 0 and result.quality == () and result.answer == "The mean of x is 0.01."


class ContentProvider(OneQuery):
    """Answers in plain content (no return_answer call), as small local models usually do."""

    def complete(self, messages, tools, *, timeout_s):
        if not self.calls:
            return super().complete(messages, tools, timeout_s=timeout_s)
        self.calls.append(copy.deepcopy(messages))
        return ModelResponse("r", self.answers.pop(0), [], ModelUsage())


def run_content(answers, *, guard=True, question="What is the mean of column target?", frames=None):
    provider = ContentProvider(answers)
    result = DataQueryMission(provider, Tools()).run(DataMissionRequest(
        task_id="t", question=question, database_description="a table", model="m",
        policy=MissionPolicy(data_quality_guard=guard, enable_specialists=False),
        quality=profile_frames(frames or missing_frame(0.7))))
    return result, provider


def test_a_plain_content_reply_is_not_a_way_around_the_guard():
    off, _ = run_content([CONFIDENT], guard=False)
    assert off.answer == CONFIDENT and off.termination_reason == "content_answer"      # before
    result, provider = run_content([CONFIDENT, CONFIDENT])
    assert result.quality_cautions_appended and result.review_repairs == 1
    assert result.answer.startswith("Caution: 70% of the values in column target are missing")
    assert provider.calls[-1][-1]["content"].startswith("Answer review requires repair: data quality")


def test_a_content_reply_that_states_the_caution_after_repair_is_kept_as_written():
    said = "Caution: 70% of the values in column target are missing (140 of 200); the mean of the rest is 10.03."
    result, _ = run_content([CONFIDENT, said])
    assert result.answer == said and not result.quality_cautions_appended


def test_a_content_reply_for_a_healthy_question_is_untouched():
    result, _ = run_content(["The mean of x is 0.01."], question="What is the mean of column x?")
    assert result.answer == "The mean of x is 0.01." and result.review_repairs == 0
