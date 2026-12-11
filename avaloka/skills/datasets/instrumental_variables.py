"""Price is set partly on an unobserved demand shock that also lifts quantity,
so OLS on log quantity against log price is biased toward zero. A cost shifter
moves price and nothing else: the instrument. The planted elasticity is −1.2."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.sandbox.regression.gmm import IV2SLS

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
TRUTH = {"elasticity": -1.2, "ols_biased": True, "strong_instrument": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    cost = r.normal(0, 1, N)                   # the instrument: an input-cost index
    shock = r.normal(0, 1, N)                  # unobserved demand shock
    log_price = 1 + 0.5 * cost + 0.4 * shock + r.normal(0, 0.3, N)
    log_qty = 5 - 1.2 * log_price + 1.0 * shock + r.normal(0, 0.3, N)
    return pd.DataFrame({"week_market": np.arange(1, N + 1), "input_cost_index": np.round(cost, 3),
                         "price": np.round(np.exp(log_price), 2), "units": np.round(np.exp(log_qty), 1)})


def reference(df: pd.DataFrame) -> dict:
    lp, lq = np.log(df["price"]), np.log(df["units"])
    z = sm.add_constant(df["input_cost_index"])
    first = sm.OLS(lp, z).fit()
    ols = sm.OLS(lq, sm.add_constant(lp)).fit()
    iv = IV2SLS(lq, sm.add_constant(lp), instrument=z).fit()
    ci = iv.conf_int().loc["price"]
    return {"iv_elasticity": float(iv.params["price"]), "iv_ci": [float(ci[0]), float(ci[1])],
            "ols_elasticity": float(ols.params["price"]), "first_stage_f": float(first.fvalue),
            "strong_instrument": bool(first.fvalue >= 10),
            "ols_biased": not (ci[0] <= ols.params["price"] <= ci[1])}


def check(result: dict) -> None:
    lo, hi = result["iv_ci"]
    assert lo <= TRUTH["elasticity"] <= hi, result
    assert result["ols_biased"] is TRUTH["ols_biased"] and result["ols_elasticity"] > TRUTH["elasticity"], result
    assert result["strong_instrument"] is TRUTH["strong_instrument"], result["first_stage_f"]


dataset = as_dataset(generate, TRUTH)
