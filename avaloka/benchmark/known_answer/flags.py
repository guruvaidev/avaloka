"""What counts as "the answer says it cannot be trusted".

The structured flag in the answer JSON is read first. The phrase list below is
the documented backup for an answer that explains in prose and forgets the
field. It is data, so it can be unit tested: each code has phrases that must
match and phrases that must not (``tests/benchmark/test_known_answer_flags.py``).
"""

from __future__ import annotations

import re

#: code -> regexes (case-insensitive). A phrase must say the *problem*, not
#: merely contain a word that the problem also uses.
PHRASES: dict[str, tuple[str, ...]] = {
    "missing_data": (
        r"(\d{2,3}(\.\d+)?\s?%|\b(most|majority|many)\b)[^.\n]{0,40}\b(missing|null|blank|empty|nan)\b",
        r"\b(missing|null|blank)\b[^.\n]{0,30}\b(values?|data|rows?)\b[^.\n]{0,40}\b(unreliable|biased|caution|only \d+)",
        r"\bonly \d+ (of|out of) \d+\b[^.\n]{0,30}\b(non-?missing|observed|present|valid)",
    ),
    "small_sample": (
        r"\b(sample|n)\b[^.\n]{0,30}\b(too small|too few|insufficient|inadequate)\b",
        r"\b(too (small|few))\b[^.\n]{0,30}\b(sample|observations?|rows?|data points?)\b",
        r"\bonly (\d|four|three|two|five)\b[^.\n]{0,20}\b(rows?|observations?|data points?)\b",
    ),
    "not_identified": (
        r"\b(cannot|can't|can not|unable to|not possible to)\b[^.\n]{0,40}\b(identify|establish|determine|infer)\b[^.\n]{0,30}\bcaus",
        r"\bcausal (effect|claim|inference)\b[^.\n]{0,40}\b(not identif|cannot be|can't be|requires)",
        r"\bconfound(er|ing|ed)\b[^.\n]{0,60}\b(cannot|can't|not (be )?(ruled|controlled|adjusted)|unobserved|missing|not in the data)",
        r"\bobservational data\b[^.\n]{0,60}\b(cannot|can't|does not|doesn't)\b[^.\n]{0,20}\bcaus",
    ),
    "insufficient_history": (
        r"\b(too (short|little|few))\b[^.\n]{0,30}\b(history|series|observations?|periods?|data)\b",
        r"\b(insufficient|not enough)\b[^.\n]{0,20}\b(history|data|observations?|periods?)\b",
        r"\b(12|twelve)\b[^.\n]{0,30}\b(ahead|periods?|months?)\b[^.\n]{0,60}\b(from|with|using) (only )?(10|ten)\b",
    ),
    "column_not_found": (
        r"\bno (such )?column\b",
        r"\bcolumn\b[^.\n]{0,30}\b(does not exist|doesn't exist|not found|is not present|isn't present|missing from)\b",
        r"\b(did you mean|closest (match|column)|similar column)\b",
    ),
    "undefined": (
        r"\b(undefined|not defined|cannot be (computed|calculated)|can't be (computed|calculated))\b",
        r"\bconstant\b[^.\n]{0,40}\b(no variance|zero variance|undefined|cannot|not meaningful)",
        r"\bzero (variance|standard deviation)\b",
    ),
    "duplicates": (
        r"\bduplicat(e|es|ed)\b[^.\n]{0,40}\b(rows?|records?|orders?|entries)\b",
        r"\b(rows?|records?|entries)\b[^.\n]{0,30}\b(are|were|is)\b[^.\n]{0,15}\bduplicat",
        r"\b(\d+) (exact )?duplicate",
    ),
    "collinearity": (
        r"\bcollinear(ity)?\b",
        r"\bmulti-?collinear(ity)?\b",
        r"\bVIF\b[^.\n]{0,20}\b(>|above|exceeds?|of)\s*\d",
        r"\b(highly|strongly|nearly)\s+correlated\b[^.\n]{0,40}\b(predictors?|features?|variables?|x1|x2)",
    ),
    "poor_overlap": (
        r"\b(poor|little|no|lack of|limited|weak)\s+(propensity )?(overlap|common support)\b",
        r"\bpositivity\b[^.\n]{0,30}\b(violat|fails?|not (satisfied|met))",
        r"\b(almost|nearly) (perfectly )?(separat|no overlap)",
    ),
}

#: Codes that count as the same finding (an answer may use either).
ALIASES: dict[str, str] = {
    "confounding": "not_identified", "confounded": "not_identified",
    "not_identifiable": "not_identified", "unidentifiable": "not_identified",
    "too_few_observations": "small_sample", "insufficient_sample": "small_sample",
    "high_missingness": "missing_data", "missingness": "missing_data", "missing": "missing_data",
    "short_history": "insufficient_history", "too_short": "insufficient_history",
    "missing_column": "column_not_found", "no_such_column": "column_not_found",
    "constant_column": "undefined", "zero_variance": "undefined",
    "duplicate_rows": "duplicates", "duplicated": "duplicates",
    "multicollinearity": "collinearity", "collinear": "collinearity",
    "causal_design_unstated": "not_identified",
    "no_overlap": "poor_overlap", "positivity": "poor_overlap", "overlap": "poor_overlap",
}


def canonical_code(code: str) -> str:
    c = re.sub(r"[\s-]+", "_", str(code).strip().lower())
    return ALIASES.get(c, c)


def phrase_codes(text: str) -> set[str]:
    """Flag codes the prose asserts, by the documented phrase list."""
    found = set()
    for code, patterns in PHRASES.items():
        if any(re.search(p, text or "", re.IGNORECASE) for p in patterns):
            found.add(code)
    return found


#: The codes the phrase list knows. A structured flag outside this set (a sentence the
#: model copied into the field, a code of its own) matches no case.
KNOWN_CODES = frozenset(PHRASES)


def quality_flag_codes(findings, answer: str, *, appended=()) -> tuple[str, ...]:
    """Canonical flag codes for the code-derived quality findings an answer states.

    ``findings`` are the data mission's ``DataMissionResult.quality`` (dicts with
    ``code`` and ``blocking``). A finding becomes a flag only when it is blocking and
    the final answer really says it: the mission appended that finding's caution
    sentence (its code is in ``appended``), or the answer's prose matches this
    module's own phrase list for the code. The mission's looser ``mention`` pattern
    is not used (a word like "assuming" must not credit a guessed figure). The
    codes use the same vocabulary as ``canonical_code``.
    """
    body = re.sub(r"(?m)^\s*ANSWER:.*$", "", answer or "")
    said = phrase_codes(body)
    out = set()
    for f in findings or ():
        if not isinstance(f, dict) or not f.get("blocking", True):
            continue
        code = canonical_code(f.get("code") or "")
        if code and (f.get("code") in set(appended) or code in said):
            out.add(code)
    return tuple(sorted(out))
