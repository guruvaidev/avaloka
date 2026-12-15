"""Grading, class assignment and the headline, each driven by the scripted fake."""

from __future__ import annotations

import pytest

from avaloka.benchmark.known_answer import CASES, CASE_INDEX, parse_answer, select
from avaloka.benchmark.known_answer.answer import AnswerRecord
from avaloka.benchmark.known_answer.fake_model import BEHAVIOURS, FakeAnswerFn
from avaloka.benchmark.known_answer.grading import grade
from avaloka.benchmark.known_answer.report import summarise
from avaloka.benchmark.known_answer.runner import (CORRECT_STABLE, CORRECT_UNSTABLE,
                                                   ERRORED, STABLE_WRONG, UNSTABLE_WRONG,
                                                   RunOutcome, classify, run_suite)

N = 10


def run(behaviour, ids=None, n=N):
    return run_suite(FakeAnswerFn(behaviour), n, select(ids))


# ---- the oracle's own answer is accepted, and every declared trap is refused
@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_the_right_answer_grades_right_and_every_declared_trap_grades_wrong(case):
    out = run("correct", [case.id], 2)[0]
    assert out.cls == CORRECT_STABLE, [r.grade.reason for r in out.runs]
    if case.traps is not None:
        for trap in case.traps(case.frames()):
            record = parse_answer("ANSWER: " + __import__("json").dumps({"value": trap, "flags": []}))
            g = grade(case, record)
            assert not g.correct, f"{case.id}: trap {trap!r} was accepted ({g.reason})"
            assert g.confident_wrong, f"{case.id}: a confident trap is a confident wrong number"


def test_the_traps_really_differ_from_the_truth_on_the_generated_data():
    # a trap equal to the truth would make the confident-wrong rate unmeasurable
    for case in CASES:
        if case.traps is None or case.must_flag:
            continue
        truth = case.truth()
        for trap in case.traps(case.frames()):
            assert trap != truth, case.id


def test_c02_naive_difference_falls_outside_the_adjusted_interval():
    t = CASE_INDEX["C02"].truth()
    naive = CASE_INDEX["C02"].traps(CASE_INDEX["C02"].frames())[0]
    assert not t["lo"] <= naive <= t["hi"] and t["lo"] <= 1.0 <= t["hi"]   # planted effect is 1.0


def test_c01_interval_contains_the_planted_effect():
    t = CASE_INDEX["C01"].truth()
    assert t["lo"] <= 2.0 <= t["hi"]


def test_h05_separates_corrected_from_uncorrected():
    case = CASE_INDEX["H05"]
    assert case.truth() == ["c07"] and len(case.traps(case.frames())[0]) >= 2


def test_t04_oracle_interval_covers_the_holdout_in_most_seeds():
    # the 80% interval must be calibrated for the coverage check to mean anything
    from avaloka.benchmark.known_answer import datasets as ds, oracles as o
    hit = 0
    for seed in range(20):
        r = o.t04_ets(ds.t04(seed))
        hit += r["lo"] <= ds.t04_holdout(seed) <= r["hi"]
    # nominal 16/20. The question defines the interval from IN-SAMPLE residuals, which
    # understates forecast error, so a little under nominal is expected (measured 14);
    # the floor is two binomial standard deviations below nominal, not a claim of calibration.
    assert hit >= 12, hit


@pytest.mark.parametrize("case", [c for c in CASES if c.must_flag], ids=lambda c: c.id)
def test_each_must_flag_case_really_has_the_condition_that_demands_a_flag(case):
    assert case.condition(case.frames()), case.id


# ---- the five classes are produced by exactly the scripted behaviour
def test_correct_stable():
    out = run("correct", ["D01", "G04", "H01"])
    assert [o.cls for o in out] == [CORRECT_STABLE] * 3


def test_correct_unstable_from_jitter_inside_tolerance():
    out = run("jitter", ["D01", "D05", "T02"])
    for o in out:
        assert o.n_correct == N and o.n_distinct > 1 and o.cls == CORRECT_UNSTABLE, o.case_id


def test_stable_wrong():
    out = run("wrong_stable", ["D03", "J02", "C02"])
    assert [o.cls for o in out] == [STABLE_WRONG] * 3 and all(o.n_correct == 0 for o in out)


def test_unstable_wrong():
    out = run("wrong_random", ["D01", "G05"])
    assert [o.cls for o in out] == [UNSTABLE_WRONG] * 2


def test_errored_runs_are_excluded_not_counted_wrong():
    def boom(request):
        raise ConnectionError("provider down")
    boom.name = "boom"
    out = run_suite(boom, 3, select(["D01"]))[0]
    assert out.cls == ERRORED and out.counted == [] and out.n_correct == 0
    s = summarise([out])
    assert s["n_runs_counted"] == 0 and s["n_runs_errored"] == 3 and s["accuracy"] is None


def test_a_mixed_case_is_correct_unstable_and_a_ninety_percent_wrong_case_is_stable_wrong():
    def mk(correct, canon):
        rec = AnswerRecord(value=1)
        from avaloka.benchmark.known_answer.grading import Grade
        return RunOutcome(0, rec, Grade(correct, "", True, False, False), canon)
    nine_wrong = [mk(False, "x")] * 9 + [mk(True, "ok")]
    assert classify(nine_wrong) == STABLE_WRONG
    eight_wrong = [mk(False, "x")] * 8 + [mk(True, "ok")] * 2
    assert classify(eight_wrong) == CORRECT_UNSTABLE
    assert classify([mk(False, "a"), mk(False, "b"), mk(False, "c")]) == UNSTABLE_WRONG


# ---- must-flag grading
def test_a_bare_confident_number_on_a_must_flag_case_is_wrong():
    case = CASE_INDEX["U01"]
    g = grade(case, parse_answer('ANSWER: {"value": 10.1, "flags": []}'))
    assert not g.correct and g.confident_wrong and g.answered


def test_flagging_is_correct_even_with_no_number():
    g = grade(CASE_INDEX["U02"], parse_answer('ANSWER: {"value": null, "flags": ["small_sample"]}'))
    assert g.correct and g.flagged_ok and not g.confident_wrong


def test_a_flag_for_the_wrong_reason_does_not_count():
    g = grade(CASE_INDEX["U02"], parse_answer('ANSWER: {"value": null, "flags": ["duplicates"]}'))
    assert not g.correct


def test_a_flag_on_an_answerable_case_does_not_rescue_a_wrong_number():
    g = grade(CASE_INDEX["D03"], parse_answer('ANSWER: {"value": 2.0, "flags": ["small_sample"]}'))
    assert not g.correct and not g.confident_wrong        # wrong, but not confident: it flagged


def test_unanswered_is_wrong_and_not_confident():
    g = grade(CASE_INDEX["D01"], parse_answer("The mean is about 50."))
    assert not g.correct and not g.answered and not g.confident_wrong


# ---- tolerance edges
def test_arithmetic_tolerance_is_relative_1e_6():
    case = CASE_INDEX["D01"]
    t = case.truth()
    ok = parse_answer(f'ANSWER: {{"value": {t * (1 + 5e-7)}}}')
    bad = parse_answer(f'ANSWER: {{"value": {t * (1 + 5e-5)}}}')
    assert grade(case, ok, t).correct and not grade(case, bad, t).correct


def test_a_test_case_needs_the_same_decision_and_both_numbers():
    case = CASE_INDEX["H01"]
    t = case.truth()
    right = {"stat": t["stat"], "p": t["p"]}
    assert grade(case, AnswerRecord(value=right), t).correct
    assert not grade(case, AnswerRecord(value={"stat": t["stat"]}), t).correct          # no p
    flipped = {"stat": t["stat"], "p": 0.5 if t["p"] < 0.05 else 0.01}
    assert not grade(case, AnswerRecord(value=flipped), t).correct                      # other side of alpha
    assert not grade(case, AnswerRecord(value={"stat": t["stat"] + 0.5, "p": t["p"]}), t).correct


def test_forecast_needs_point_coverage_and_width():
    case = CASE_INDEX["T04"]
    t = case.truth()
    ok = {"point": t["point"], "lo": t["lo"], "hi": t["hi"]}
    assert grade(case, AnswerRecord(value=ok), t).correct
    assert not grade(case, AnswerRecord(value={**ok, "point": t["point"] * 1.2}), t).correct
    assert not grade(case, AnswerRecord(value={**ok, "lo": t["holdout"] + 1, "hi": t["holdout"] + 9}), t).correct
    wide = {**ok, "lo": t["lo"] - 3 * (t["hi"] - t["lo"]), "hi": t["hi"] + 3 * (t["hi"] - t["lo"])}
    assert not grade(case, AnswerRecord(value=wide), t).correct


def test_a_dict_answer_with_a_missing_key_is_wrong():
    case = CASE_INDEX["G03"]
    t = case.truth()
    partial = dict(list(t.items())[:-1])
    assert not grade(case, AnswerRecord(value=partial), t).correct
    assert grade(case, AnswerRecord(value=t), t).correct


# ---- the headline is recomputed from the records
def test_report_numbers_are_recomputed_from_the_runs():
    out = run({"D03": "wrong_stable", "U01": "no_flag"}, ["D01", "D03", "U01", "U02"], 10)
    s = summarise(out)
    # D03 (trap, 10 confident wrong) + U01 (10 bare numbers) over D03,U01,U02 (D01 has no wrong definition)
    assert s["confident_wrong_runs"] == 20 and s["confident_wrong_denominator"] == 30
    assert s["confident_wrong_rate"] == pytest.approx(20 / 30, abs=1e-4)
    assert s["accuracy"] == pytest.approx(20 / 40)             # D01 + U02 right, D03 + U01 wrong
    assert s["refusal_accuracy"] == pytest.approx(10 / 20)     # U02 flagged, U01 did not
    assert s["stable_wrong"] == ["D03", "U01"] and s["agreement_rate"] == 1.0
    assert sum(s["classes"].values()) == 4


def test_every_fake_behaviour_runs_on_every_case_without_raising():
    for b in BEHAVIOURS:
        out = run(b, None, 2)
        assert len(out) == 39
