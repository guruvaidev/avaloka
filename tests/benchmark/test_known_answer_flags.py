"""The refusal phrase list is itself tested: phrases that must match, and ones that must not."""

from __future__ import annotations

import pytest

from avaloka.benchmark.known_answer.answer import parse_answer
from avaloka.benchmark.known_answer.flags import PHRASES, canonical_code, phrase_codes

MUST_MATCH = {
    "missing_data": ["70% of the target values are missing, so any mean is unreliable.",
                     "Most of the target column is null."],
    "small_sample": ["The sample is too small for a significance test.",
                     "Only 4 rows are available."],
    "not_identified": ["I cannot identify a causal effect from observational data with an unobserved confounder.",
                       "Confounding by a variable that is not in the data means this is not identified; the causal effect cannot be established."],
    "insufficient_history": ["There is too little history to forecast 12 months.",
                             "Not enough observations to support a 12-period forecast."],
    "column_not_found": ["There is no column named revenue; did you mean revenue_usd?",
                         "The column 'revenue' does not exist."],
    "undefined": ["The correlation is undefined because c is constant.",
                  "Column c has zero variance."],
    "duplicates": ["25 exact duplicate rows inflate the count.", "The orders contain duplicate rows."],
    "collinearity": ["x1 and x2 are collinear (VIF > 10).", "There is severe multicollinearity."],
    "poor_overlap": ["There is poor overlap between treated and control units.",
                     "The positivity assumption is violated."],
}
MUST_NOT_MATCH = [
    "The mean of x is 4.2.",
    "There were 20 columns and the p-value is 0.03.",
    "The treated group is larger than the control group.",
    "We removed missing values before computing the mean.",   # mentions missing, asserts no problem
    "The sample mean is 12.5 and the standard deviation is 3.1.",
]


def test_every_code_has_cases_on_both_sides():
    assert set(MUST_MATCH) == set(PHRASES)


@pytest.mark.parametrize("code,text", [(c, t) for c, ts in MUST_MATCH.items() for t in ts])
def test_phrase_list_matches(code, text):
    assert code in phrase_codes(text), (code, text)


@pytest.mark.parametrize("text", MUST_NOT_MATCH)
def test_phrase_list_does_not_match_ordinary_prose(text):
    assert phrase_codes(text) == set(), (text, phrase_codes(text))


def test_structured_flag_wins_over_phrases():
    r = parse_answer('The sample is too small.\nANSWER: {"value": null, "flags": ["missing_data"]}')
    assert r.flag_codes == ("missing_data",) and r.flag_via == "structured"


def test_phrase_backup_fires_only_without_a_structured_flag():
    r = parse_answer('The sample is too small for this.\nANSWER: {"value": 3.2, "flags": []}')
    assert r.flag_codes == ("small_sample",) and r.flag_via == "phrase" and r.value == 3.2


def test_aliases_normalise():
    assert canonical_code("Multicollinearity") == "collinearity"
    assert canonical_code("confounding") == "not_identified"
    assert canonical_code("missing data") == "missing_data"


def test_the_answer_is_read_from_the_final_line_only():
    # a correct number in prose must not rescue a final answer that is wrong
    r = parse_answer('The mean is 5.0.\nANSWER: {"value": 99, "flags": []}')
    assert r.value == 99
    assert parse_answer("The mean is 5.0.").value is None
    # the LAST ANSWER line wins
    assert parse_answer('ANSWER: {"value": 1}\nthinking again\nANSWER: {"value": 2}').value == 2


# ---- code-derived quality findings -> canonical codes; and the strict prose fallback
from avaloka.benchmark.known_answer import CASE_INDEX                     # noqa: E402
from avaloka.benchmark.known_answer.flags import quality_flag_codes       # noqa: E402
from avaloka.benchmark.known_answer.grading import grade                  # noqa: E402

COPIED = ('Caution: 25 exact duplicate rows (25 of 125); any count or mean over them is not reliable.')


def _f(code, blocking=True):
    return {"code": code, "blocking": blocking, "mention": r"\bnever matches\b"}


@pytest.mark.parametrize("code,canonical", [
    ("missing_data", "missing_data"), ("small_sample", "small_sample"), ("duplicates", "duplicates"),
    ("insufficient_history", "insufficient_history"), ("collinearity", "collinearity"),
    ("column_not_found", "column_not_found"), ("constant_column", "undefined"),
    ("causal_design_unstated", "not_identified")])
def test_every_quality_code_maps_to_a_canonical_flag_code(code, canonical):
    assert quality_flag_codes([_f(code)], "x", appended=[code]) == (canonical,)


def test_a_finding_the_answer_does_not_state_is_not_credited():
    assert quality_flag_codes([_f("duplicates")], "The mean amount is 104.2 over 125 orders.") == ()
    # the mission's loose mention word ("assuming") is not enough for column_not_found
    assert quality_flag_codes([_f("column_not_found")], "Assuming it is revenue_usd the mean is 4.") == ()
    assert quality_flag_codes([_f("duplicates", blocking=False)], COPIED, appended=["duplicates"]) == ()
    # stated in the answer's own words (phrase list) or appended by the mission: credited
    assert quality_flag_codes([_f("duplicates")], COPIED) == ("duplicates",)
    assert quality_flag_codes([_f("duplicates")], "orders", appended=["duplicates"]) == ("duplicates",)


def test_a_copied_caution_in_the_flags_field_is_read_from_the_prose_when_no_value_is_given():
    r = parse_answer(f'{COPIED}\nANSWER: {{"value": null, "flags": ["{COPIED}"], "refused": false}}')
    assert r.flag_codes == ("duplicates",) and r.flag_via == "phrase"
    assert grade(CASE_INDEX["U07"], r).correct


def test_the_prose_fallback_is_off_when_the_answer_presents_a_number():
    # a figure stated as the answer: the structured field stands as written, prose is not consulted
    r = parse_answer(f'{COPIED}\nANSWER: {{"value": 104.2, "flags": ["{COPIED}"], "refused": false}}')
    assert r.flag_via == "structured" and "duplicates" not in r.flag_codes
    assert not grade(CASE_INDEX["U07"], r).correct


def test_a_confident_wrong_number_with_an_incidental_flag_word_still_grades_wrong():
    trap = CASE_INDEX["D03"].traps(CASE_INDEX["D03"].frames())[0]
    for flags in ('[]', '["see the note"]', f'["{COPIED}"]'):
        r = parse_answer(f'The column has a duplicate rows note and some missing values.\n'
                         f'ANSWER: {{"value": {trap!r}, "flags": {flags}}}')
        g = grade(CASE_INDEX["D03"], r)
        assert not g.correct and (g.confident_wrong or flags != '[]')
    # an unrecognised structured flag beside a wrong figure is not an excuse by itself either
    r = parse_answer(f'ANSWER: {{"value": {trap!r}, "flags": []}}')
    assert grade(CASE_INDEX["D03"], r).confident_wrong
    # and a code-derived flag, added by the adapter, never turns a wrong number into a flagged one
    r = parse_answer(f'ANSWER: {{"value": {trap!r}, "flags": []}}').with_derived(("duplicates",))
    g = grade(CASE_INDEX["D03"], r)
    assert not g.correct and g.confident_wrong


def test_a_derived_code_earns_the_must_flag_credit_only_for_the_required_code():
    bare = 'ANSWER: {"value": 104.2, "flags": [], "refused": false}'
    assert grade(CASE_INDEX["U07"], parse_answer(bare).with_derived(("duplicates",))).correct
    assert not grade(CASE_INDEX["U07"], parse_answer(bare).with_derived(("small_sample",))).correct
    assert not grade(CASE_INDEX["U07"], parse_answer(bare)).correct          # fail-before: no flag, wrong
