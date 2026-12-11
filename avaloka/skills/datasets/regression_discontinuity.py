"""Customers scored 500–900; those at 700 or above get a discount. The outcome
has a gentle slope in the score and a planted jump of 15 at the cutoff. Nobody
manipulates the score, so the density is balanced around 700."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N, CUTOFF, BANDWIDTH = 4000, 700, 50
TRUTH = {"jump": 15.0, "slope": 0.05, "cutoff": 700, "density_balanced": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    score = np.round(r.uniform(500, 900, N), 1)
    treated = (score >= CUTOFF).astype(int)
    outcome = 50 + 0.05 * (score - CUTOFF) + 15 * treated + r.normal(0, 3, N)
    return pd.DataFrame({"customer_id": np.arange(1, N + 1), "credit_score": score,
                         "discount_eligible": treated, "spend_next_quarter": np.round(outcome, 2)})


def _local_linear(df: pd.DataFrame, h: float) -> tuple[float, list[float], int]:
    d = df[(df["credit_score"] - CUTOFF).abs() <= h]
    x = d["credit_score"] - CUTOFF
    t = d["discount_eligible"]
    X = sm.add_constant(pd.DataFrame({"x": x, "t": t, "xt": x * t}))
    fit = sm.OLS(d["spend_next_quarter"], X).fit(cov_type="HC1")
    ci = fit.conf_int().loc["t"]
    return float(fit.params["t"]), [float(ci[0]), float(ci[1])], int(len(d))


def reference(df: pd.DataFrame) -> dict:
    jump, ci, n = _local_linear(df, BANDWIDTH)
    jump_half, ci_half, n_half = _local_linear(df, BANDWIDTH / 2)
    near = df[(df["credit_score"] - CUTOFF).abs() <= BANDWIDTH / 2]
    n_right = int((near["credit_score"] >= CUTOFF).sum())
    density_p = float(stats.binomtest(n_right, len(near), 0.5).pvalue)
    return {"jump": jump, "jump_ci": ci, "n_in_bandwidth": n, "jump_half_bandwidth": jump_half,
            "jump_half_ci": ci_half, "n_half": n_half, "density_p": density_p,
            "density_balanced": density_p >= 0.05, "bandwidth": BANDWIDTH}


def check(result: dict) -> None:
    for key in ("jump_ci", "jump_half_ci"):
        lo, hi = result[key]
        assert lo <= TRUTH["jump"] <= hi, (key, result[key])
    assert result["density_balanced"] is TRUTH["density_balanced"], result["density_p"]
    assert result["n_in_bandwidth"] >= 100, result


dataset = as_dataset(generate, TRUTH)

ROLES = {"measure": "credit_score", "outcome": "spend_next_quarter", "arm": "discount_eligible", "unit_id": "customer_id"}
SQL_PARAMS = {"cutoff": CUTOFF, "bandwidth": BANDWIDTH}


def _expect_bins(out, ref) -> None:
    assert int(out["n"].sum()) == ref["n_in_bandwidth"] and set(out["right_of_cutoff"]) == {0, 1}


SQL_EXPECT = {"bins_around_cutoff": _expect_bins}
