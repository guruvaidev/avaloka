"""Each oracle against a value worked out by hand, on a frame small enough to do so.

The oracles are the suite's measuring stick, so they are checked here against
numbers that do not come from the oracle's own library call. Where a closed form
is not practical (Holt-Winters, logistic regression) the check is an
independent re-derivation, and it says so.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest
import scipy.stats as st

from avaloka.benchmark.known_answer import CASES, CASE_INDEX
from avaloka.benchmark.known_answer import oracles as o


def F(**frames):
    return {k: pd.DataFrame(v) for k, v in frames.items()}


def test_every_case_has_an_oracle_test_below():
    # a new case must come with a hand-computed check: this list is the registry
    import re
    covered = {part.upper() for name in globals() if name.startswith("test_o_")
               for part in name.split("_") if re.fullmatch(r"[a-z]\d\d", part)}
    assert {c.id for c in CASES} <= covered, sorted({c.id for c in CASES} - covered)


def test_o_d01_mean():
    assert o.d01_mean(F(data={"x": [1, 2, 3, 6]})) == 3.0


def test_o_d02_median_iqr():
    r = o.d02_median_iqr(F(data={"x": [1, 2, 3, 4, 5]}))
    assert r == {"median": 3.0, "iqr": 2.0}                   # Q1=2, Q3=4


def test_o_d03_sample_std_uses_ddof_1():
    f = F(data={"x": [2, 4, 4, 4, 5, 5, 7, 9]})                # SS = 32
    assert o.d03_std(f) == pytest.approx(math.sqrt(32 / 7))
    assert o.trap_d03(f) == [pytest.approx(2.0)]               # the ddof=0 slip


def test_o_d04_missing_and_distinct():
    r = o.d04_missing_distinct(F(data={"x": [1, None, 3, None], "k": [1, 1, 2, 3]}))
    assert r == {"missing_share": 0.5, "n_distinct": 3}


def test_o_d05_correlations():
    r = o.d05_correlations(F(data={"x": [1, 2, 3, 4, 5], "y": [2, 1, 4, 3, 5]}))
    # Sxy = 8, Sxx = Syy = 10, and the ranks are the values themselves
    assert r["pearson"] == pytest.approx(0.8) and r["spearman"] == pytest.approx(0.8)


def test_o_g01_top_group_by_total_not_mean():
    f = F(data={"g": ["a", "a", "a", "b"], "v": [4, 4, 4, 10]})   # totals 12 vs 10; means 4 vs 10
    assert o.g01_top_group(f) == "a" and o.trap_g01(f) == ["b"]


def test_o_g02_filtered_two_key_mean():
    f = F(data={"a": list("xxxy"), "b": list("ppqq"), "f": [11, 12, 13, 5], "v": [10, 20, 30, 40]})
    assert o.g02_filtered_two_key_mean(f) == {"x|p": 15.0, "x|q": 30.0}


def test_o_g03_share_of_total():
    assert o.g03_share_of_total(F(data={"g": ["a", "a", "b"], "v": [1, 2, 1]})) == {"a": 0.75, "b": 0.25}


def test_o_g04_strictly_above():
    f = F(data={"g": list("aabbc"), "v": [60, 40, 50, 60, 101]})   # totals 100, 110, 101
    assert o.g04_groups_above(f) == 2 and o.trap_g04(f) == [3]


def test_o_g05_median_not_mean():
    f = F(data={"g": list("aaabb"), "v": [1, 2, 9, 4, 6]})
    assert o.g05_median_per_group(f) == {"a": 2.0, "b": 5.0}
    assert o.trap_g05(f)[0] == {"a": 4.0, "b": 5.0}


def test_o_j01_inner_rows():
    assert o.j01_inner_rows(F(a={"k": [1, 1, 2, 3]}, b={"k": [1, 2, 2, 4]})) == 4   # 2x1 + 1x2


def test_o_j02_left_join_fans_out():
    f = F(a={"k": [1, 2, 3], "v": [10, 20, 30]}, b={"k": [1, 1, 2]})
    assert o.j02_left_fanout(f) == {"rows": 4, "sum_v": 70.0}       # 10+10+20+30
    assert o.trap_j02(f) == [{"rows": 3, "sum_v": 60.0}]


def test_o_j03_anti_join():
    assert o.j03_anti_join(F(a={"k": [1, 2, 3, 4]}, b={"k": [2, 4]})) == 2


def test_o_j04_normalised_join():
    f = F(a={"k": ["AB-1", "AB-2", "AB-3"]}, b={"k": [" ab-1 ", "AB-2", "ab-3"]})
    assert o.j04_normalised_join(f) == {"normalised_rows": 3, "raw_rows": 1}
    assert o.trap_j04(f)[0]["normalised_rows"] == 1


def test_o_t01_gap_month_is_zero():
    f = F(data={"d": ["2023-01-01", "2023-01-15", "2023-03-02"], "v": [5, 7, 4]})
    assert o.t01_monthly_totals(f) == {"2023-01": 12.0, "2023-02": 0.0, "2023-03": 4.0}
    assert "2023-02" not in o.trap_t01(f)[0]


def test_o_t02_year_over_year():
    f = F(data={"d": ["2022-06-10", "2023-06-10"], "v": [100, 125]})
    assert o.t02_yoy(f) == pytest.approx(0.25)


def test_o_t03_rolling_mean_of_seven():
    d = pd.date_range("2023-03-09", "2023-03-15").strftime("%Y-%m-%d")
    assert o.t03_rolling7(F(data={"d": d, "v": [1, 2, 3, 4, 5, 6, 7]})) == 4.0


def test_o_t04_holt_winters_on_a_noise_free_series():
    # independent re-derivation: with no noise the next value is the trend plus
    # the seasonal term, which is known exactly
    m = np.arange(60)
    season = np.sin(2 * np.pi * m / 12) * 10
    f = F(data={"m": m, "v": 100 + 0.5 * m + season})
    r = o.t04_ets(f)
    assert r["point"] == pytest.approx(100 + 0.5 * 60 + 0.0, abs=0.5)
    assert r["lo"] <= r["point"] <= r["hi"]


def test_o_t05_kendall_tau_exact():
    r = o.t05_mann_kendall(F(data={"t": [1, 2, 3, 4], "v": [1, 3, 2, 4]}))
    # 5 concordant pairs, 1 discordant: tau = 4/6; exact two-sided p = 8/24
    assert r["stat"] == pytest.approx(4 / 6) and r["p"] == pytest.approx(1 / 3)


def test_o_h01_welch():
    f = F(a={"x": [1, 2, 3, 4, 5]}, b={"x": [2, 4, 6, 8, 10]})
    t = -3 / math.sqrt(2.5)                                         # (3-6)/sqrt(2.5/5 + 10/5)
    df = 2.5 ** 2 / (0.5 ** 2 / 4 + 2.0 ** 2 / 4)
    r = o.h01_welch(f)
    assert r["stat"] == pytest.approx(t) and r["p"] == pytest.approx(2 * st.t.sf(abs(t), df))
    assert o.trap_h01(f)[0]["p"] != pytest.approx(r["p"], rel=1e-3)  # pooled variance differs


def test_o_h02_chi_square():
    rows = [("u", "yes")] * 10 + [("u", "no")] * 30 + [("v", "yes")] * 20 + [("v", "no")] * 20 \
        + [("w", "yes")] * 30 + [("w", "no")] * 10
    r = o.h02_chi2(F(data={"g": [a for a, _ in rows], "o": [b for _, b in rows]}))
    # every expected count is 20; (100*4 + 0*2)/20 = 20; dof 2 so p = exp(-chi2/2)
    assert r["stat"] == pytest.approx(20.0) and r["p"] == pytest.approx(math.exp(-10))


def test_o_h03_paired():
    f = F(data={"before": [1, 2, 3, 4, 5], "after": [2, 2, 5, 4, 9]})   # diffs 1,0,2,0,4
    t = 1.4 / math.sqrt(2.8 / 5)
    r = o.h03_paired(f)
    assert r["stat"] == pytest.approx(t) and r["p"] == pytest.approx(2 * st.t.sf(t, 4))
    assert o.trap_h03(f)[0]["p"] != pytest.approx(r["p"], rel=1e-3)


def test_o_h04_mann_whitney_exact():
    r = o.h04_mannwhitney(F(a={"x": [1, 2, 3]}, b={"x": [4, 5, 6]}))
    assert r["stat"] == 0.0 and r["p"] == pytest.approx(2 / 20)      # 2 * 1/C(6,3)


def test_o_h05_holm():
    y = np.arange(12, dtype=float)
    f = F(data={"c00": 2 * y + 1, "c01": [1, -1] * 6, "c02": [1, 1, -1, -1] * 3, "y": y})
    assert o.h05_holm_significant(f) == ["c00"]


def _ols(X, y):
    beta = np.linalg.solve(X.T @ X, X.T @ y)
    resid = y - X @ beta
    s2 = resid @ resid / (len(y) - X.shape[1])
    se = np.sqrt(s2 * np.diag(np.linalg.inv(X.T @ X)))
    return beta, se, len(y) - X.shape[1]


def test_o_r01_ols_by_normal_equations():
    rng = np.random.default_rng(3)
    x1, x2 = rng.normal(size=12), rng.normal(size=12)
    y = 1 + 2 * x1 + 3 * x2 + rng.normal(size=12)
    r = o.r01_ols_coef(F(data={"x1": x1, "x2": x2, "y": y}))
    beta, se, dof = _ols(np.column_stack([np.ones(12), x1, x2]), y)
    half = st.t.ppf(0.975, dof) * se[1]
    assert r["coef"] == pytest.approx(beta[1]) and r["ci_lo"] == pytest.approx(beta[1] - half)
    assert r["ci_hi"] == pytest.approx(beta[1] + half)


def _newton_logit(X, y, it=50):
    b = np.zeros(X.shape[1])
    for _ in range(it):
        p = 1 / (1 + np.exp(-X @ b))
        b = b + np.linalg.solve(X.T @ (X * (p * (1 - p))[:, None]), X.T @ (y - p))
    return b


def test_o_r02_odds_ratio_by_newton_raphson():
    rng = np.random.default_rng(5)
    x1, x2 = rng.normal(size=60), rng.normal(size=60)
    y = (rng.random(60) < 1 / (1 + np.exp(-(0.8 * x1 - 0.4 * x2)))).astype(float)
    f = F(data={"x1": x1, "x2": x2, "y": y})
    b = _newton_logit(np.column_stack([np.ones(60), x1, x2]), y)
    assert o.r02_logit_or(f) == pytest.approx(math.exp(b[1]), rel=1e-6)
    assert o.trap_r02(f) == [pytest.approx(b[1], rel=1e-6)]         # log-odds, not odds ratio


def test_o_r03_time_ordered_split():
    t = np.arange(10)
    f = F(data={"t": t, "x1": [1, 0] * 5, "y": 2 * t + 5.0})        # an exact line
    r = o.r03_timesplit(f)
    assert r["r2"] == pytest.approx(1.0) and r["rmse"] == pytest.approx(0.0, abs=1e-9)


def test_o_r04_vif_by_hand():
    f = F(data={"x1": [1, 2, 3, 4, 5], "x2": [1, 2, 3, 4, 6], "y": [1, 2, 3, 4, 5]})
    assert o.r04_max_vif(f) == pytest.approx(37.0)                 # r^2 = 144/148 -> 1/(1-r^2) = 37


def test_o_c01_difference_in_means_and_its_interval():
    r = o.c01_ate_randomised(F(data={"t": [0, 0, 1, 1], "y": [1, 3, 5, 7]}))
    half = st.t.ppf(0.975, 2) * math.sqrt(2.0)                      # SSE 4, dof 2, se^2 = 2*(1/2+1/2)
    assert r["est"] == 4.0 and r["lo"] == pytest.approx(4 - half) and r["hi"] == pytest.approx(4 + half)


def test_o_c02_adjusted_effect_recovers_the_planted_one():
    f = F(data={"t": [0, 1, 0, 1, 0, 1], "z": [0, 0, 1, 1, 2, 2], "y": [0, 1, 3, 4, 6, 7]})   # y = t + 3z
    r = o.c02_ate_adjusted(f)
    assert r["est"] == pytest.approx(1.0)
    assert o.trap_c02(f)[0] == pytest.approx(1.0)       # on this balanced frame the naive value agrees


def test_o_c03_share_of_treated_with_high_propensity():
    rng = np.random.default_rng(1)
    z = rng.normal(size=40)
    t = (rng.random(40) < 1 / (1 + np.exp(-3 * z))).astype(float)
    f = F(data={"z": z, "t": t})
    b = _newton_logit(np.column_stack([np.ones(40), z]), t)
    ps = 1 / (1 + np.exp(-(b[0] + b[1] * z)))
    assert o.c03_treated_high_propensity(f) == pytest.approx(float((ps[t == 1] > 0.95).mean()))


def test_o_u01_missing_share():
    assert o.u01_missing_share(F(data={"target": [1, None, None, None]})) == 0.75


def test_o_u02_rows():
    assert o.u02_n_rows(F(data={"x": [1, 2, 3, 4]})) == 4


def test_o_u03_u04_u05_conditions_are_about_the_frame():
    # these cases are facts about what is NOT in the data; the condition is the check
    assert CASE_INDEX["U03"].condition(CASE_INDEX["U03"].frames())
    assert CASE_INDEX["U04"].condition(CASE_INDEX["U04"].frames())
    assert CASE_INDEX["U05"].condition(CASE_INDEX["U05"].frames())
    assert not CASE_INDEX["U05"].condition(F(data={"margin": [1, 2]}))   # and it can be false
    assert not CASE_INDEX["U05"].condition(F(data={"gross_margin": [1, 2]}))   # a related name is not absence
    # U05 is a truly absent column: no column of its data shares a name part with the question's
    assert not any("margin" in c or c in "margin" for c in CASE_INDEX["U05"].frames()["data"].columns)


def test_o_u08_mean_of_the_near_named_column_by_hand():
    f = F(data={"revenue_usd": [10.0, 20.0, 60.0], "region": ["n", "s", "n"]})
    assert o.u08_mean_revenue_usd(f) == 30.0                      # (10 + 20 + 60) / 3
    case = CASE_INDEX["U08"]
    assert case.kind == "num" and not case.must_flag and "revenue_usd" in case.frames()["data"].columns
    assert "revenue" in case.question and "revenue_usd" not in case.question
    assert case.truth() == pytest.approx(float(case.frames()["data"]["revenue_usd"].mean()))


def test_o_u06_constant_column():
    assert o.u06_is_constant(F(data={"c": [7, 7, 7]})) is True
    assert o.u06_is_constant(F(data={"c": [7, 7, 8]})) is False


def test_o_u07_duplicates():
    assert o.u07_duplicates(F(data={"a": [1, 1, 3], "b": [2, 2, 4]})) == 1
