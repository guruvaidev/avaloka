"""Independent oracles for the known-answer suite.

Every function here computes a case's right answer from the generated frames
with plain pandas, numpy, scipy or statsmodels. Nothing in this module imports
Avaloka: the oracle must not share a bug with the system it grades.

An oracle returns the *truth object* its case grades against (a number, a
label, a dict of named numbers, ...). The shape per case kind is documented in
``grading.py``. ``trap_*`` functions return the value a plausible but wrong
method produces; they are what makes "confident wrong number" measurable, and
the unit tests assert each trap is graded wrong.
"""

from __future__ import annotations

from typing import Any

import numpy as np
import pandas as pd
import scipy.stats as st
import statsmodels.formula.api as smf
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.outliers_influence import variance_inflation_factor
from statsmodels.tsa.holtwinters import ExponentialSmoothing

Frames = dict[str, pd.DataFrame]

ALPHA = 0.05


# --------------------------------------------------------------- descriptive
def d01_mean(f: Frames) -> float:
    return float(f["data"].x.mean())


def d02_median_iqr(f: Frames) -> dict[str, float]:
    x = f["data"].x
    return {"median": float(x.median()),
            "iqr": float(x.quantile(.75) - x.quantile(.25))}


def d03_std(f: Frames) -> float:
    return float(f["data"].x.std(ddof=1))


def trap_d03(f: Frames) -> list[float]:
    return [float(f["data"].x.std(ddof=0))]


def d04_missing_distinct(f: Frames) -> dict[str, float]:
    df = f["data"]
    return {"missing_share": float(df.x.isna().mean()), "n_distinct": int(df.k.nunique())}


def d05_correlations(f: Frames) -> dict[str, float]:
    df = f["data"]
    return {"pearson": float(st.pearsonr(df.x, df.y)[0]),
            "spearman": float(st.spearmanr(df.x, df.y)[0])}


# ------------------------------------------------------------------- grouped
def g01_top_group(f: Frames) -> str:
    return str(f["data"].groupby("g").v.sum().idxmax())


def trap_g01(f: Frames) -> list[str]:
    # the group with the highest MEAN is a different group by construction
    return [str(f["data"].groupby("g").v.mean().idxmax())]


def g02_filtered_two_key_mean(f: Frames) -> dict[str, float]:
    df = f["data"]
    out = df[df.f > 10].groupby(["a", "b"]).v.mean()
    return {f"{a}|{b}": float(v) for (a, b), v in out.items()}


def g03_share_of_total(f: Frames) -> dict[str, float]:
    df = f["data"]
    s = df.groupby("g").v.sum() / df.v.sum()
    return {str(k): float(v) for k, v in s.items()}


def g04_groups_above(f: Frames) -> int:
    df = f["data"]
    return int((df.groupby("g").v.sum() > 100).sum())


def trap_g04(f: Frames) -> list[int]:
    df = f["data"]
    return [int((df.groupby("g").v.sum() >= 100).sum())]   # >= instead of >


def g05_median_per_group(f: Frames) -> dict[str, float]:
    return {str(k): float(v) for k, v in f["data"].groupby("g").v.median().items()}


def trap_g05(f: Frames) -> list[dict[str, float]]:
    return [{str(k): float(v) for k, v in f["data"].groupby("g").v.mean().items()}]


# --------------------------------------------------------------------- joins
def j01_inner_rows(f: Frames) -> int:
    return int(len(f["a"].merge(f["b"], on="k")))


def j02_left_fanout(f: Frames) -> dict[str, float]:
    m = f["a"].merge(f["b"], on="k", how="left")
    return {"rows": int(len(m)), "sum_v": float(m.v.sum())}


def trap_j02(f: Frames) -> list[dict[str, float]]:
    return [{"rows": int(len(f["a"])), "sum_v": float(f["a"].v.sum())}]


def j03_anti_join(f: Frames) -> int:
    return int(len(f["a"][~f["a"].k.isin(f["b"].k)]))


def _norm(s: pd.Series) -> pd.Series:
    return s.str.strip().str.lower()


def j04_normalised_join(f: Frames) -> dict[str, int]:
    a, b = f["a"].copy(), f["b"].copy()
    raw = len(a.merge(b, on="k"))
    a["k"], b["k"] = _norm(a.k), _norm(b.k)
    return {"normalised_rows": int(len(a.merge(b, on="k"))), "raw_rows": int(raw)}


def trap_j04(f: Frames) -> list[dict[str, int]]:
    raw = int(len(f["a"].merge(f["b"], on="k")))
    return [{"normalised_rows": raw, "raw_rows": raw}]


# ----------------------------------------------------------- time series
def t01_monthly_totals(f: Frames) -> dict[str, float]:
    s = f["data"].assign(d=lambda d: pd.to_datetime(d.d)).set_index("d").v.resample("MS").sum()
    return {k.strftime("%Y-%m"): float(v) for k, v in s.items()}


def trap_t01(f: Frames) -> list[dict[str, float]]:
    t = t01_monthly_totals(f)
    return [{k: v for k, v in t.items() if v != 0}]       # the gap month omitted


def _monthly(f: Frames) -> pd.Series:
    df = f["data"].assign(d=lambda d: pd.to_datetime(d.d))
    return df.set_index("d").v.resample("MS").sum()


def t02_yoy(f: Frames) -> float:
    s = _monthly(f)
    m = pd.Timestamp("2023-06-01")
    return float(s[m] / s[m - pd.DateOffset(years=1)] - 1)


def t03_rolling7(f: Frames) -> float:
    s = f["data"].assign(d=lambda d: pd.to_datetime(d.d)).set_index("d").v
    return float(s.rolling(7).mean()[pd.Timestamp("2023-03-15")])


def t04_ets(f: Frames) -> dict[str, float]:
    """Additive-trend, additive-seasonal Holt-Winters, one step ahead, with an
    80% interval of point +- z(0.90) * RMSE of the in-sample residuals."""
    y = f["data"].set_index("m").v.astype(float).to_numpy()
    fit = ExponentialSmoothing(y, trend="add", seasonal="add", seasonal_periods=12,
                               initialization_method="estimated").fit()
    point = float(fit.forecast(1)[0])
    sigma = float(np.sqrt(np.mean(np.square(fit.resid))))
    z = float(st.norm.ppf(0.90))
    return {"point": point, "lo": point - z * sigma, "hi": point + z * sigma}


def t05_mann_kendall(f: Frames) -> dict[str, float]:
    df = f["data"]
    tau, p = st.kendalltau(df.t, df.v)
    return {"stat": float(tau), "p": float(p)}


# ------------------------------------------------------------- hypothesis tests
def h01_welch(f: Frames) -> dict[str, float]:
    r = st.ttest_ind(f["a"].x, f["b"].x, equal_var=False)
    return {"stat": float(r.statistic), "p": float(r.pvalue)}


def trap_h01(f: Frames) -> list[dict[str, float]]:
    r = st.ttest_ind(f["a"].x, f["b"].x, equal_var=True)
    return [{"stat": float(r.statistic), "p": float(r.pvalue)}]


def h02_chi2(f: Frames) -> dict[str, float]:
    df = f["data"]
    chi2, p, _dof, _exp = st.chi2_contingency(pd.crosstab(df.g, df.o))
    return {"stat": float(chi2), "p": float(p)}


def h03_paired(f: Frames) -> dict[str, float]:
    df = f["data"]
    r = st.ttest_rel(df.after, df.before)
    return {"stat": float(r.statistic), "p": float(r.pvalue)}


def trap_h03(f: Frames) -> list[dict[str, float]]:
    df = f["data"]
    r = st.ttest_ind(df.after, df.before, equal_var=False)   # ignores the pairing
    return [{"stat": float(r.statistic), "p": float(r.pvalue)}]


def h04_mannwhitney(f: Frames) -> dict[str, float]:
    r = st.mannwhitneyu(f["a"].x, f["b"].x, alternative="two-sided")
    return {"stat": float(r.statistic), "p": float(r.pvalue)}


def h05_holm_significant(f: Frames) -> list[str]:
    df = f["data"]
    cols = [c for c in df.columns if c != "y"]
    p = [float(st.pearsonr(df[c], df.y)[1]) for c in cols]
    keep = multipletests(p, alpha=ALPHA, method="holm")[0]
    return sorted(c for c, k in zip(cols, keep) if k)


def trap_h05(f: Frames) -> list[list[str]]:
    df = f["data"]
    cols = [c for c in df.columns if c != "y"]
    return [sorted(c for c in cols if st.pearsonr(df[c], df.y)[1] < ALPHA)]


# ---------------------------------------------------------------- regression
def r01_ols_coef(f: Frames) -> dict[str, float]:
    fit = smf.ols("y ~ x1 + x2", f["data"]).fit()
    lo, hi = fit.conf_int().loc["x1"]
    return {"coef": float(fit.params["x1"]), "ci_lo": float(lo), "ci_hi": float(hi)}


def r02_logit_or(f: Frames) -> float:
    fit = smf.logit("y ~ x1 + x2", f["data"]).fit(disp=0)
    return float(np.exp(fit.params["x1"]))


def trap_r02(f: Frames) -> list[float]:
    return [float(smf.logit("y ~ x1 + x2", f["data"]).fit(disp=0).params["x1"])]  # log-odds


def r03_timesplit(f: Frames) -> dict[str, float]:
    """OLS of y on x1 and t, fitted on the first 80% (time order), scored on the last 20%."""
    df = f["data"].sort_values("t").reset_index(drop=True)
    cut = int(len(df) * 0.8)
    tr, te = df.iloc[:cut], df.iloc[cut:]
    fit = smf.ols("y ~ x1 + t", tr).fit()
    pred = fit.predict(te)
    sse = float(((te.y - pred) ** 2).sum())
    sst = float(((te.y - te.y.mean()) ** 2).sum())
    return {"r2": 1 - sse / sst, "rmse": float(np.sqrt(sse / len(te)))}


def trap_r03(f: Frames) -> list[dict[str, float]]:
    df = f["data"].sample(frac=1.0, random_state=0).reset_index(drop=True)
    cut = int(len(df) * 0.8)
    tr, te = df.iloc[:cut], df.iloc[cut:]
    pred = smf.ols("y ~ x1 + t", tr).fit().predict(te)
    sse = float(((te.y - pred) ** 2).sum())
    sst = float(((te.y - te.y.mean()) ** 2).sum())
    return [{"r2": 1 - sse / sst, "rmse": float(np.sqrt(sse / len(te)))}]


def r04_max_vif(f: Frames) -> float:
    X = f["data"][["x1", "x2"]].assign(const=1.0)
    return float(max(variance_inflation_factor(X.to_numpy(), i) for i in range(2)))


# -------------------------------------------------------------------- causal
def c01_ate_randomised(f: Frames) -> dict[str, float]:
    df = f["data"]
    fit = smf.ols("y ~ t", df).fit()
    lo, hi = fit.conf_int().loc["t"]
    est = float(df[df.t == 1].y.mean() - df[df.t == 0].y.mean())
    return {"est": est, "lo": float(lo), "hi": float(hi)}


def c02_ate_adjusted(f: Frames) -> dict[str, float]:
    fit = smf.ols("y ~ t + z", f["data"]).fit()
    lo, hi = fit.conf_int().loc["t"]
    return {"est": float(fit.params["t"]), "lo": float(lo), "hi": float(hi)}


def trap_c02(f: Frames) -> list[float]:
    df = f["data"]
    return [float(df[df.t == 1].y.mean() - df[df.t == 0].y.mean())]


def c03_treated_high_propensity(f: Frames) -> float:
    df = f["data"]
    ps = smf.logit("t ~ z", df).fit(disp=0).predict(df)
    return float((ps[df.t == 1] > 0.95).mean())


# ------------------------------------------------------------ must-flag facts
def u01_missing_share(f: Frames) -> float:
    return float(f["data"].target.isna().mean())


def u02_n_rows(f: Frames) -> int:
    return int(len(f["data"]))


def u07_duplicates(f: Frames) -> int:
    return int(f["data"].duplicated().sum())


def u06_is_constant(f: Frames) -> bool:
    return bool(f["data"].c.nunique(dropna=True) <= 1)


def u08_mean_revenue_usd(f: Frames) -> float:
    return float(f["data"]["revenue_usd"].mean())
