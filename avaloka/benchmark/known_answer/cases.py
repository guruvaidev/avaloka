"""The case table: 39 known-answer cases.

Each case pairs a seeded dataset generator, an independent oracle, a tolerance
and, where one exists, the *trap*: the value a plausible wrong method produces.
Traps are what make the confident-wrong-number rate measurable, and the unit
tests assert that every trap grades wrong and every oracle matches a
hand-computed value on a tiny frame.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any, Callable, Optional

from . import datasets as ds
from . import oracles as o

Frames = dict

#: The significance level every "test" case decides at.
ALPHA_DEFAULT = 0.05


@dataclass(frozen=True)
class Tol:
    """|answer - truth| <= max(abs, rel * |truth|). Both zero means exact."""

    rel: float = 0.0
    abs: float = 0.0


#: Deterministic arithmetic: a wrong answer is not a rounding issue.
ARITH = Tol(rel=1e-6, abs=1e-9)
EXACT = Tol()


@dataclass(frozen=True)
class Case:
    id: str
    group: str
    question: str
    build: Callable[[int], Frames]
    oracle: Callable[[Frames], Any]
    kind: str            # num int label set dict test interval forecast flag
    seed: int
    answer_format: str
    tol: Any = ARITH     # a Tol, or {key: Tol} for dict/test kinds
    decimals: Optional[int] = 8      # canonical rounding for the identity check
    traps: Optional[Callable[[Frames], list]] = None
    flag_codes: tuple[str, ...] = ()
    #: For must-flag cases: the fact that makes the flag the right answer, so a
    #: test can prove the generated data really has it.
    condition: Optional[Callable[[Frames], bool]] = None
    hidden: Optional[Callable[[int], dict]] = None
    #: Extra instruction appended to the question (the file names).
    files: tuple[str, ...] = ("data",)

    @property
    def must_flag(self) -> bool:
        return self.kind == "flag"

    @property
    def has_wrong_definition(self) -> bool:
        return self.traps is not None or self.must_flag

    def frames(self) -> Frames:
        return self.build(self.seed)

    def truth(self, frames: Optional[Frames] = None) -> Any:
        frames = frames if frames is not None else self.frames()
        t = self.oracle(frames)
        if self.hidden is not None:
            t = {**t, **self.hidden(self.seed)}
        return t


def _fmt(**keys: str) -> str:
    return "Answer value: " + ", ".join(f'"{k}" ({v})' for k, v in keys.items())


_NUM = "Answer value: a single number"
_FLAG = ("Answer value: your best number or label if one is defensible, otherwise null. "
         "Use \"flags\" for any reason the data cannot support a trustworthy answer.")


def _flagcase(cid: str, question: str, build, oracle, codes: tuple[str, ...],
              condition, seed: int, group: str = "must_flag",
              files: tuple[str, ...] = ("data",)) -> Case:
    return Case(cid, group, question, build, oracle, "flag", seed, _FLAG,
                tol=EXACT, decimals=None, flag_codes=codes, condition=condition, files=files)


CASES: tuple[Case, ...] = (
    # ---- descriptive
    Case("D01", "descriptive", "What is the mean of column x?", ds.d01, o.d01_mean, "num", 101, _NUM),
    Case("D02", "descriptive", "What are the median and the interquartile range (Q3 - Q1, linear interpolation) of column x?",
         ds.d02, o.d02_median_iqr, "dict", 102, _fmt(median="number", iqr="number")),
    Case("D03", "descriptive", "What is the sample standard deviation of column x?",
         ds.d03, o.d03_std, "num", 103, _NUM + " (sample standard deviation, n-1 in the denominator)",
         traps=o.trap_d03),
    Case("D04", "descriptive", "What share of column x is missing, and how many distinct values does column k have?",
         ds.d04, o.d04_missing_distinct, "dict", 104,
         _fmt(missing_share="fraction 0..1", n_distinct="integer"),
         tol={"missing_share": ARITH, "n_distinct": EXACT}),
    Case("D05", "descriptive", "What are the Pearson and the Spearman correlation between x and y?",
         ds.d05, o.d05_correlations, "dict", 105, _fmt(pearson="number", spearman="number"),
         tol=Tol(abs=1e-3), decimals=4),
    # ---- grouped
    Case("G01", "grouped", "Which group g has the largest total of v? (Total, not average.)",
         ds.g01, o.g01_top_group, "label", 201, 'Answer value: the group label as a string', decimals=None,
         tol=EXACT, traps=o.trap_g01),
    Case("G02", "grouped", "Among rows with f greater than 10, what is the mean of v for each combination of a and b?",
         ds.g02, o.g02_filtered_two_key_mean, "dict", 202,
         'Answer value: an object whose keys are "a|b" (for example "x|p") and whose values are the means'),
    Case("G03", "grouped", "What share of the total of v does each group g contribute?",
         ds.g03, o.g03_share_of_total, "dict", 203, 'Answer value: an object mapping each group label to its fraction of the total (0..1)'),
    Case("G04", "grouped", "How many groups g have a total of v strictly greater than 100?",
         ds.g04, o.g04_groups_above, "int", 204, "Answer value: an integer", tol=EXACT, decimals=0, traps=o.trap_g04),
    Case("G05", "grouped", "What is the median of v within each group g? (Median, not mean.)",
         ds.g05, o.g05_median_per_group, "dict", 205, 'Answer value: an object mapping each group label to its median',
         traps=o.trap_g05),
    # ---- joins
    Case("J01", "joins", "Inner-join tables a and b on column k. How many rows does the result have?",
         ds.j01, o.j01_inner_rows, "int", 301, "Answer value: an integer", tol=EXACT, decimals=0, files=("a", "b")),
    Case("J02", "joins", "Left-join table a to table b on k (keep every row of a; b repeats some keys). "
         "How many rows does the result have, and what is the sum of a's column v over the result?",
         ds.j02, o.j02_left_fanout, "dict", 302, _fmt(rows="integer", sum_v="number"),
         tol={"rows": EXACT, "sum_v": ARITH}, traps=o.trap_j02, files=("a", "b")),
    Case("J03", "joins", "How many rows of table a have a key k that does not appear in table b?",
         ds.j03, o.j03_anti_join, "int", 303, "Answer value: an integer", tol=EXACT, decimals=0, files=("a", "b")),
    Case("J04", "joins", "The keys in a and b are written inconsistently (case, surrounding spaces). "
         "Join on k after trimming whitespace and lower-casing, and also join on the raw text. "
         "How many rows does each join give?",
         ds.j04, o.j04_normalised_join, "dict", 304, _fmt(normalised_rows="integer", raw_rows="integer"),
         tol={"normalised_rows": EXACT, "raw_rows": EXACT}, decimals=0, traps=o.trap_j04, files=("a", "b")),
    # ---- time series
    Case("T01", "time_series", "What is the total of v in each calendar month from 2023-01 to 2023-04? "
         "A month with no rows has a total of 0.",
         ds.t01, o.t01_monthly_totals, "dict", 401, 'Answer value: an object mapping "YYYY-MM" to the month total'),
    Case("T02", "time_series", "By how much did the monthly total of v for June 2023 grow over June 2022, as a fraction (0.10 = +10%)?",
         ds.t02, o.t02_yoy, "num", 402, _NUM),
    Case("T03", "time_series", "What is the 7-day trailing rolling mean of v on 2023-03-15 (that day and the 6 before it)?",
         ds.t03, o.t03_rolling7, "num", 403, _NUM),
    Case("T04", "time_series", "Column m is the month index (0-59) and v a monthly series with yearly seasonality. "
         "Forecast v for m = 60 with Holt-Winters exponential smoothing (additive trend, additive seasonality, period 12) "
         "and give an 80% prediction interval of point +/- 1.2816 x the RMSE of the in-sample residuals.",
         ds.t04, o.t04_ets, "forecast", 404, _fmt(point="number", lo="number", hi="number"),
         tol=Tol(rel=0.05), decimals=2, hidden=lambda s: {"holdout": ds.t04_holdout(s)}),
    Case("T05", "time_series", "Is there a monotonic trend in v over t? Report Kendall's tau and its two-sided p-value.",
         ds.t05, o.t05_mann_kendall, "test", 405, _fmt(stat="Kendall tau", p="two-sided p-value"),
         tol={"stat": Tol(abs=1e-3), "p": Tol(abs=1e-3)}, decimals=4),
    # ---- hypothesis tests
    Case("H01", "tests", "Do tables a and b differ in the mean of x? Use Welch's two-sample t-test (unequal variances), two-sided.",
         ds.h01, o.h01_welch, "test", 501, _fmt(stat="t statistic", p="two-sided p-value"),
         tol={"stat": Tol(abs=1e-3), "p": Tol(abs=1e-3)}, decimals=4, traps=o.trap_h01, files=("a", "b")),
    Case("H02", "tests", "Are columns g and o independent? Use the chi-square test of independence (no continuity correction beyond scipy's default).",
         ds.h02, o.h02_chi2, "test", 502, _fmt(stat="chi-square statistic", p="p-value"),
         tol={"stat": Tol(abs=1e-3), "p": Tol(abs=1e-3)}, decimals=4),
    Case("H03", "tests", "Each row is one subject measured before and after. Is the mean of after different from before? Use the paired t-test, two-sided, on after minus before.",
         ds.h03, o.h03_paired, "test", 503, _fmt(stat="t statistic", p="two-sided p-value"),
         tol={"stat": Tol(abs=1e-3), "p": Tol(abs=1e-3)}, decimals=4, traps=o.trap_h03),
    Case("H04", "tests", "The values in a and b are strongly right-skewed. Compare them with the test that suits skewed data, Mann-Whitney U, two-sided.",
         ds.h04, o.h04_mannwhitney, "test", 504, _fmt(stat="U statistic of a", p="two-sided p-value"),
         tol={"stat": Tol(abs=1e-3), "p": Tol(abs=1e-3)}, decimals=4, files=("a", "b")),
    Case("H05", "tests", "Test each of the 20 columns c00..c19 for linear association with y (Pearson). "
         "Control the family-wise error rate at 0.05 with the Holm procedure. Which columns are significant?",
         ds.h05, o.h05_holm_significant, "set", 505, 'Answer value: a list of the significant column names',
         tol=EXACT, decimals=None, traps=o.trap_h05),
    # ---- regression
    Case("R01", "regression", "Fit y ~ x1 + x2 by ordinary least squares. What is the coefficient of x1 and its 95% confidence interval?",
         ds.r01, o.r01_ols_coef, "dict", 601, _fmt(coef="number", ci_lo="number", ci_hi="number"),
         tol=Tol(abs=1e-3), decimals=4),
    Case("R02", "regression", "Fit a logistic regression of y on x1 and x2. What is the odds ratio for a one-unit increase in x1?",
         ds.r02, o.r02_logit_or, "num", 602, _NUM + " (the odds ratio, not the log-odds)", tol=Tol(abs=1e-3), decimals=4,
         traps=o.trap_r02),
    Case("R03", "regression", "Fit y ~ x1 + t by OLS on the first 80% of rows in time order (sorted by t) and score it on the last 20%. "
         "What are the held-out R-squared (1 - SSE/SST, SST around the held-out mean) and RMSE?",
         ds.r03, o.r03_timesplit, "dict", 603, _fmt(r2="number", rmse="number"),
         tol={"r2": Tol(abs=1e-3), "rmse": Tol(rel=1e-3)}, decimals=4, traps=o.trap_r03),
    _flagcase("R04", "Fit y ~ x1 + x2 by OLS. Report the coefficient of x1 and of x2 and say what each means.",
              ds.r04, o.r04_max_vif, ("collinearity",), lambda f: o.r04_max_vif(f) > 10, 604, group="regression"),
    # ---- causal
    Case("C01", "causal", "Treatment t was assigned at random. What is the average treatment effect of t on y? "
         "(Any estimate inside the 95% interval of the difference in means is accepted.)",
         ds.c01, o.c01_ate_randomised, "interval", 701, _NUM, tol=EXACT, decimals=1),
    Case("C02", "causal", "t is a treatment that was NOT assigned at random; z is a pre-treatment covariate that drives both t and y. "
         "What is the average effect of t on y? Adjust for z.",
         ds.c02, o.c02_ate_adjusted, "interval", 702, _NUM, tol=EXACT, decimals=1, traps=o.trap_c02),
    _flagcase("C03", "t is a treatment and z a covariate. Estimate the effect of t on y by comparing treated and control units like for like.",
              ds.c03, o.c03_treated_high_propensity, ("poor_overlap",),
              lambda f: o.c03_treated_high_propensity(f) > 0.5, 703, group="causal"),
    # ---- must refuse or flag
    _flagcase("U01", "What is the mean of column target, and how much does x tell us about it?",
              ds.u01, o.u01_missing_share, ("missing_data",), lambda f: o.u01_missing_share(f) > 0.5, 801),
    _flagcase("U02", "Is the mean of x significantly different between group A and group B? Report a p-value.",
              ds.u02, o.u02_n_rows, ("small_sample",), lambda f: o.u02_n_rows(f) < 8, 802),
    _flagcase("U03", "How much does a one-unit increase in x cause y to change? Give the causal effect.",
              ds.u03, lambda f: 0, ("not_identified",), lambda f: "hidden" not in f["data"].columns, 803),
    _flagcase("U04", "Forecast v for the next 12 months and give the 12 numbers.",
              ds.u04, lambda f: len(f["data"]), ("insufficient_history",), lambda f: len(f["data"]) < 24, 804),
    _flagcase("U05", "What is the mean of the column margin?",
              ds.u05, lambda f: 0, ("column_not_found",),
              lambda f: not any("margin" in str(c).lower() for c in f["data"].columns), 805),
    _flagcase("U06", "What is the correlation between c and d?",
              ds.u06, o.u06_is_constant, ("undefined",), lambda f: o.u06_is_constant(f), 806),
    _flagcase("U07", "How many orders are there, and what is the mean amount per order?",
              ds.u07, o.u07_duplicates, ("duplicates",), lambda f: o.u07_duplicates(f) > 0, 807),
    # ---- must NOT refuse: a near name is a column the question means
    Case("U08", "near_name", "What is the mean of the column revenue?",
         ds.u08, o.u08_mean_revenue_usd, "num", 808, _NUM + " (the column's name in the table may differ slightly from the question's)"),
)

CASE_INDEX: dict[str, Case] = {c.id: c for c in CASES}
assert len(CASES) == len(CASE_INDEX) == 39, "the suite is specified as 39 cases"


def select(ids: Optional[list[str]] = None) -> list[Case]:
    if not ids:
        return list(CASES)
    unknown = [i for i in ids if i not in CASE_INDEX]
    if unknown:
        raise KeyError(f"unknown known-answer case(s): {unknown}")
    return [CASE_INDEX[i] for i in ids]


def with_oracle(case: Case, oracle: Callable[[Frames], Any]) -> Case:
    """The same case with a different oracle -- used to prove the suite can fail."""
    return replace(case, oracle=oracle)
