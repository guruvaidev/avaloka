"""The official DataAgentBench scoring, and the labels a score must carry.

The upstream README states the protocol in two places, quoted here so the code can
be checked against it:

* submission: "Collect results from **5 runs** on **all queries** across **all
  datasets**" -- 54 queries over 12 datasets, 270 trials.
* scoring: "Pass@1 is the mean over datasets of each dataset's average per-query
  pass rate."  A query's pass rate is its passing runs over its runs; a dataset's
  rate is the mean over its queries; the score is the mean over the 12 datasets
  (each dataset weighs the same, however many queries it has).
* the leaderboard counts a missing or contaminated trial as a non-pass, and says what
  the figure would be without it ("excluding them gives ...").

So the primary figure here counts a missing trial and a trial flagged for leakage as
a non-pass, and the variant that leaves missing trials out is reported beside it.

A score is also labelled with whether the dataset hints file was used and whether the
prompt is tuned to DAB. The two are never merged: ``score_by_label`` keeps the
hints and no-hints figures apart.
"""

from __future__ import annotations

import math
import re
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any, Iterable, Optional

OFFICIAL_RUNS = 5
OFFICIAL_QUERIES = 54
OFFICIAL_DATASETS = 12

#: DAB validators accept the answer anywhere in the text, so a long, number-heavy
#: answer can pass by accident. The final answer must be short and final.
MAX_ANSWER_CHARS = 800
MAX_NUMBERS_IN_ANSWER = 8


def wilson(k: int, n: int, z: float = 1.96) -> Optional[tuple[float, float]]:
    """Wilson score interval for k successes in n trials; None when n is 0."""
    if n <= 0:
        return None
    p = k / n
    denom = 1 + z * z / n
    centre = (p + z * z / (2 * n)) / denom
    half = z * math.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / denom
    return (max(0.0, centre - half), min(1.0, centre + half))


@dataclass(frozen=True)
class Labels:
    hints_used: bool
    tuned_prompt: bool

    def __post_init__(self) -> None:
        for name in ("hints_used", "tuned_prompt"):
            if not isinstance(getattr(self, name), bool):
                raise TypeError(f"{name} must be an explicit True or False, not "
                                f"{getattr(self, name)!r}: every score is labelled yes or no")

    def as_dict(self) -> dict[str, str]:
        return {"hints_used": "yes" if self.hints_used else "no",
                "tuned_prompt": "yes" if self.tuned_prompt else "no"}


@dataclass
class TrialRow:
    dataset: str
    query: str
    run: int
    passed: bool
    #: the trial was found to have obtained the answer another way (see classify.leakage_findings)
    contaminated: bool = False
    error: Optional[str] = None
    answer: str = ""
    has_trace: bool = True

    @property
    def counts_as_pass(self) -> bool:
        return self.passed and not self.contaminated


@dataclass
class DatasetScore:
    dataset: str
    per_query: dict[str, float]
    pass_at_1: float
    n_trials: int
    n_passes: int
    wilson: Optional[tuple[float, float]]


@dataclass
class ProtocolScore:
    labels: Labels
    expected_runs: int
    datasets: dict[str, DatasetScore]
    #: the official figure: mean over datasets of mean over queries of passes/expected_runs
    pass_at_1: Optional[float]
    #: the same, but a query's denominator is the runs actually present
    pass_at_1_excluding_missing: Optional[float]
    pass_at_1_if_contaminated_counted: Optional[float]
    pooled_pass_rate: Optional[float]
    pooled_wilson: Optional[tuple[float, float]]
    n_trials_present: int
    n_trials_expected: int
    missing: list[tuple[str, str, int]]
    duplicate_runs: list[tuple[str, str, int]]
    contaminated: list[tuple[str, str, int]]
    official: bool
    not_official_because: list[str]
    #: trials an outage ended (no model outcome). They count as non-passes in every figure above.
    outages: list[tuple[str, str, int]] = field(default_factory=list)
    n_timeouts: int = 0
    pooled_pass_rate_excluding_outages: Optional[float] = None
    pooled_wilson_excluding_outages: Optional[tuple[float, float]] = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "labels": self.labels.as_dict(),
            "pass_at_1": self.pass_at_1,
            "pass_at_1_excluding_missing": self.pass_at_1_excluding_missing,
            "pass_at_1_if_contaminated_counted": self.pass_at_1_if_contaminated_counted,
            "pooled_pass_rate": self.pooled_pass_rate,
            "pooled_wilson_95": self.pooled_wilson,
            "n_trials_present": self.n_trials_present,
            "n_trials_expected": self.n_trials_expected,
            "official": self.official,
            "not_official_because": self.not_official_because,
            "missing": self.missing, "duplicate_runs": self.duplicate_runs,
            "contaminated": self.contaminated,
            "outages": self.outages, "n_timeouts": self.n_timeouts,
            "pooled_pass_rate_excluding_outages": self.pooled_pass_rate_excluding_outages,
            "pooled_wilson_95_excluding_outages": self.pooled_wilson_excluding_outages,
            "datasets": {k: {"pass_at_1": v.pass_at_1, "n_trials": v.n_trials, "n_passes": v.n_passes,
                             "wilson_95": v.wilson, "per_query": v.per_query}
                         for k, v in self.datasets.items()},
        }


def _mean(xs: list[float]) -> Optional[float]:
    return sum(xs) / len(xs) if xs else None


#: errors that are not a model outcome. A harness timeout is NOT one: the agent ran out of its time.
OUTAGE_PREFIXES = ("provider_error", "sut_start_error", "provisioning_error")


def score(rows: Iterable[TrialRow], expected: dict[str, list[str]], labels: Labels,
          expected_runs: int = OFFICIAL_RUNS, sandbox_verified: bool = True) -> ProtocolScore:
    """Official pass@1 over ``expected`` ({dataset: [query ids]}).

    ``official`` is True only for the whole benchmark (12 datasets, 54 queries),
    five runs each, every trial present once, and a verified sandbox. Anything else
    is a partial result and says so; it is never described as an official DAB result.
    """
    rows = list(rows)
    by_key: dict[tuple[str, str], dict[int, TrialRow]] = defaultdict(dict)
    duplicates: list[tuple[str, str, int]] = []
    for r in rows:
        if r.run in by_key[(r.dataset, r.query)]:
            duplicates.append((r.dataset, r.query, r.run))
            continue                                  # the first attempt stands; a rerun is not a replacement
        by_key[(r.dataset, r.query)][r.run] = r
    missing: list[tuple[str, str, int]] = []
    contaminated: list[tuple[str, str, int]] = []
    ds_scores: dict[str, DatasetScore] = {}
    ex_missing_rates: list[float] = []
    contam_counted: list[float] = []
    ds_ex: list[float] = []
    ds_cc: list[float] = []
    pooled_k = pooled_n = 0
    present = 0
    outages: list[tuple[str, str, int]] = []
    n_timeouts = 0
    for dataset, queries in expected.items():
        per_query: dict[str, float] = {}
        rates_ex: list[float] = []
        rates_cc: list[float] = []
        k_total = n_total = 0
        for q in queries:
            have = by_key.get((dataset, q), {})
            passes = 0
            cc_passes = 0
            for run in range(expected_runs):
                row = have.get(run)
                if row is None:
                    missing.append((dataset, q, run))
                    continue
                present += 1
                n_total += 1
                if row.contaminated:
                    contaminated.append((dataset, q, run))
                error = row.error or ""
                if error.startswith(OUTAGE_PREFIXES):
                    outages.append((dataset, q, run))
                elif error.startswith("timeout"):
                    n_timeouts += 1
                if row.counts_as_pass:
                    passes += 1
                if row.passed:
                    cc_passes += 1
            per_query[q] = passes / expected_runs
            rates_cc.append(cc_passes / expected_runs)
            if have:
                rates_ex.append(passes / len(have))
            k_total += passes
        pooled_k += k_total
        pooled_n += n_total
        ds_scores[dataset] = DatasetScore(dataset, per_query, _mean(list(per_query.values())) or 0.0,
                                          n_total, k_total, wilson(k_total, n_total))
        if rates_ex:
            ds_ex.append(_mean(rates_ex))
        ds_cc.append(_mean(rates_cc))
    n_expected = sum(len(q) for q in expected.values()) * expected_runs
    official_value = _mean([d.pass_at_1 for d in ds_scores.values()])
    why: list[str] = []
    if len(expected) != OFFICIAL_DATASETS or sum(len(q) for q in expected.values()) != OFFICIAL_QUERIES:
        why.append(f"{sum(len(q) for q in expected.values())} queries over {len(expected)} datasets, "
                   f"not {OFFICIAL_QUERIES} over {OFFICIAL_DATASETS}")
    if expected_runs != OFFICIAL_RUNS:
        why.append(f"{expected_runs} runs per query, not {OFFICIAL_RUNS}")
    if missing:
        why.append(f"{len(missing)} trial(s) missing (counted as non-passes)")
    if duplicates:
        why.append(f"{len(duplicates)} duplicate trial(s) ignored")
    if outages:
        why.append(f"{len(outages)} trial(s) ended in an infrastructure outage (counted as non-passes)")
    if not sandbox_verified:
        why.append("the isolation probe did not verify the sandbox")
    return ProtocolScore(
        labels=labels, expected_runs=expected_runs, datasets=ds_scores, pass_at_1=official_value,
        pass_at_1_excluding_missing=_mean(ds_ex), pass_at_1_if_contaminated_counted=_mean(ds_cc),
        pooled_pass_rate=(pooled_k / pooled_n) if pooled_n else None,
        pooled_wilson=wilson(pooled_k, pooled_n), n_trials_present=present,
        n_trials_expected=n_expected, missing=missing, duplicate_runs=duplicates,
        contaminated=contaminated, official=not why, not_official_because=why,
        outages=outages, n_timeouts=n_timeouts,
        pooled_pass_rate_excluding_outages=(pooled_k / (pooled_n - len(outages)))
        if pooled_n > len(outages) else None,
        pooled_wilson_excluding_outages=wilson(pooled_k, pooled_n - len(outages)))


def score_by_label(cells: Iterable[tuple[Labels, Iterable[TrialRow]]],
                   expected: dict[str, list[str]], **kw: Any) -> dict[str, ProtocolScore]:
    """One score per (hints, tuned) label. Hints and no-hints are never pooled."""
    grouped: dict[Labels, list[TrialRow]] = defaultdict(list)
    for labels, rows in cells:
        grouped[labels].extend(rows)
    return {f"hints={l.as_dict()['hints_used']},tuned={l.as_dict()['tuned_prompt']}":
            score(rows, expected, l, **kw) for l, rows in grouped.items()}


# --------------------------------------------------------------------------- short and final
_NUMBER = re.compile(r"(?<![\w.])-?\d+(?:[.,]\d+)?(?![\w])")


@dataclass
class AnswerHygiene:
    ok: bool
    chars: int
    numbers: int
    problems: list[str]


def answer_hygiene(answer: Any, max_chars: int = MAX_ANSWER_CHARS,
                   max_numbers: int = MAX_NUMBERS_IN_ANSWER) -> AnswerHygiene:
    """Flag an answer long enough, or number-heavy enough, to pass a validator by accident.

    The validators accept the gold value anywhere in the text. An answer that lists
    forty numbers contains the right one whether or not the agent found it. This does
    not change the score (the validator decides), it marks the trial so the report can
    say how many passes came from answers that could have passed by accident.
    """
    text = answer if isinstance(answer, str) else ("" if answer is None else str(answer))
    nums = len(_NUMBER.findall(text))
    problems = []
    if not text.strip():
        problems.append("empty answer")
    if len(text) > max_chars:
        problems.append(f"{len(text)} characters (limit {max_chars})")
    if nums > max_numbers:
        problems.append(f"{nums} numbers in the answer (limit {max_numbers})")
    return AnswerHygiene(not problems, len(text), nums, problems)
