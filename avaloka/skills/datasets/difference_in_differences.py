"""Forty stores, 24 weeks, twelve treated from week 13; a planted level effect.

Both arms share a common weekly trend (parallel trends hold); treated stores get
``TRUTH["effect"]`` added from the treatment week. Store-level intercepts differ so
clustering matters.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ._common import as_dataset, rng

SEED = 20261129
N_STORES, N_WEEKS, TREAT_WEEK = 40, 24, 13
TRUTH = {"effect": 12.0, "parallel_trends": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    stores = np.arange(1, N_STORES + 1)
    treated = np.isin(stores, r.choice(stores, 12, replace=False))
    intercept = r.normal(200, 15, N_STORES)
    rows = []
    for w in range(1, N_WEEKS + 1):
        trend = 0.8 * w
        for i, s in enumerate(stores):
            y = intercept[i] + trend + r.normal(0, 4)
            if treated[i] and w >= TREAT_WEEK:
                y += TRUTH["effect"]
            rows.append((s, bool(treated[i]), pd.Timestamp("2026-01-05") + pd.Timedelta(weeks=w - 1), round(y, 2)))
    return pd.DataFrame(rows, columns=["store_id", "treated", "week", "orders"])


def reference(df: pd.DataFrame) -> dict:
    d = df.copy()
    d["period"] = d["week"].rank(method="dense").astype(int)
    d["post"] = (d["period"] >= TREAT_WEEK).astype(int)
    d["t"] = d["treated"].astype(int)
    switch = d.groupby("store_id")["t"].nunique().max() > 1
    pre = d[d["post"] == 0]
    X = sm.add_constant(pd.DataFrame({"t": pre["t"], "period": pre["period"], "tp": pre["t"] * pre["period"]}))
    pre_fit = sm.OLS(pre["orders"], X).fit(cov_type="cluster", cov_kwds={"groups": pre["store_id"]})
    X = sm.add_constant(pd.DataFrame({"t": d["t"], "post": d["post"], "did": d["t"] * d["post"]}))
    fit = sm.OLS(d["orders"], X).fit(cov_type="cluster", cov_kwds={"groups": d["store_id"]})
    ci = fit.conf_int().loc["did"]
    return {"effect": float(fit.params["did"]), "interval": (float(ci[0]), float(ci[1])),
            "pre_trend_slope": float(pre_fit.params["tp"]), "pre_trend_p": float(pre_fit.pvalues["tp"]),
            "parallel_trends": bool(pre_fit.pvalues["tp"] >= 0.05), "clusters": int(d["store_id"].nunique()),
            "switchers": bool(switch), "wording": "causal" if pre_fit.pvalues["tp"] >= 0.05 and not switch else "associational"}


def check(result: dict) -> None:
    lo, hi = result["interval"]
    assert lo <= TRUTH["effect"] <= hi, result
    assert result["parallel_trends"] is TRUTH["parallel_trends"] and result["wording"] == "causal", result
    assert result["clusters"] >= 20 and not result["switchers"], result


dataset = as_dataset(generate, TRUTH)

ROLES = {"measure": "orders", "arm": "treated", "timestamp": "week", "unit_id": "store_id"}
SQL_PARAMS: dict = {}


def _expect_panel(out, ref) -> None:
    assert len(out) == N_STORES * N_WEEKS and out["treated"].sum() == 12 * N_WEEKS


SQL_EXPECT = {"panel": _expect_panel}
