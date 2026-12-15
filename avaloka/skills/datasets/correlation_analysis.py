"""Weekly spend and signups sharing a seasonal factor, plus a monotone non-linear pair.

Spend and signups each load on the same annual season (and spend has no direct
link to signups), so r ≈ 0.6 falls by more than half once season is partialled
out. Support tickets are an exponential of spend with noise: Spearman stays high
while Pearson is pulled down.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats
import statsmodels.api as sm

from ._common import as_dataset, rng

SEED = 20261129
N_WEEKS = 416          # eight years, so the seasonal dummies are well estimated
TRUTH = {"pearson_spend_signups": 0.6, "pearson_tolerance": 0.1, "nonlinear_pair": ["spend", "support_tickets"],
         "partial_drops_by_half": True, "wording": "associated"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    week = pd.date_range("2018-01-01", periods=N_WEEKS, freq="W-MON")
    season = np.sin(2 * np.pi * week.dayofyear.to_numpy() / 365.25)
    spend = 50_000 + 20_000 * season + r.normal(0, 11_550, N_WEEKS)
    signups = 2_000 + 800 * season + r.normal(0, 462, N_WEEKS)
    tickets = np.exp((spend - 50_000) / 12_000) * 40 + r.normal(0, 8, N_WEEKS)
    return pd.DataFrame({"week": week, "spend": np.round(spend, 2), "signups": np.round(signups).astype(int),
                         "support_tickets": np.round(np.clip(tickets, 0, None)).astype(int)})


def _fisher_ci(r_: float, n: int) -> list[float]:
    z = np.arctanh(r_)
    se = 1 / np.sqrt(n - 3)
    return [float(np.tanh(z - 1.96 * se)), float(np.tanh(z + 1.96 * se))]


def reference(df: pd.DataFrame) -> dict:
    pairs = [("spend", "signups"), ("spend", "support_tickets")]
    out = {"pairs": {}, "wording": "associated"}
    month = pd.get_dummies(df["week"].dt.month, drop_first=True, dtype=float)
    X = sm.add_constant(month)
    for a, b in pairs:
        d = df[[a, b]].dropna()
        assert len(d) >= 30
        r_, _ = stats.pearsonr(d[a], d[b])
        rho, _ = stats.spearmanr(d[a], d[b])
        ra = sm.OLS(d[a], X.loc[d.index]).fit().resid
        rb = sm.OLS(d[b], X.loc[d.index]).fit().resid
        partial, _ = stats.pearsonr(ra, rb)
        lo_a, hi_a = d[a].quantile([0.005, 0.995])
        lo_b, hi_b = d[b].quantile([0.005, 0.995])
        trimmed = d[d[a].between(lo_a, hi_a) & d[b].between(lo_b, hi_b)]
        r_trim, _ = stats.pearsonr(trimmed[a], trimmed[b])
        out["pairs"][f"{a}|{b}"] = {"n": int(len(d)), "pearson": float(r_), "pearson_ci": _fisher_ci(r_, len(d)),
                                    "spearman": float(rho), "partial_given_season": float(partial),
                                    "monotone_not_linear": bool(abs(rho - r_) > 0.2),
                                    "outlier_driven": bool(abs(r_trim - r_) > 0.15)}
    return out


def check(result: dict) -> None:
    ss = result["pairs"]["spend|signups"]
    assert abs(ss["pearson"] - TRUTH["pearson_spend_signups"]) <= TRUTH["pearson_tolerance"], ss
    assert ss["pearson_ci"][0] <= TRUTH["pearson_spend_signups"] <= ss["pearson_ci"][1], ss
    assert (abs(ss["partial_given_season"]) < abs(ss["pearson"]) / 2) is TRUTH["partial_drops_by_half"], ss
    nl = result["pairs"]["|".join(TRUTH["nonlinear_pair"])]
    assert nl["monotone_not_linear"] is True and nl["spearman"] > nl["pearson"] + 0.2, nl
    assert result["wording"] == TRUTH["wording"]


dataset = as_dataset(generate, TRUTH)
