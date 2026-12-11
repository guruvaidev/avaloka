"""Revenue on price, discount, region and two collinear ad columns, with noise
that grows with price (heteroscedastic), so the diagnostics have something to find.

``ad_impressions`` is ``ad_spend`` times a thousand plus a little noise: VIF must
flag the pair, and the fit proceeds without the second of them.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.diagnostic import het_breuschpagan
from statsmodels.stats.outliers_influence import variance_inflation_factor
from statsmodels.stats.stattools import durbin_watson, jarque_bera

from ._common import as_dataset, rng

SEED = 20261129
N = 600
VIF_LIMIT = 10.0
TRUTH = {"price_index_coef": 12.0, "discount_pct_coef": -80.0, "region_b_coef": 50.0,
         "collinear_pair": ["ad_spend", "ad_impressions"], "heteroscedastic": True}
PREDICTORS = ["price_index", "discount_pct", "region_b", "ad_spend", "ad_impressions"]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    price = r.normal(100, 10, N)
    discount = r.uniform(0, 30, N)
    region = r.choice(["A", "B"], N)
    ad_spend = r.uniform(10, 100, N)
    ad_impr = ad_spend * 1000 + r.normal(0, 500, N)
    noise = r.normal(0, 1, N) * (0.6 * price)         # sd rises with price
    revenue = (1000 + 12 * price - 80 * discount + 50 * (region == "B") + 0.5 * ad_spend + noise)
    return pd.DataFrame({"store_id": np.arange(1, N + 1), "price_index": np.round(price, 2),
                         "discount_pct": np.round(discount, 2), "region": region,
                         "ad_spend": np.round(ad_spend, 2), "ad_impressions": np.round(ad_impr),
                         "revenue": np.round(revenue, 2)})


def reference(df: pd.DataFrame) -> dict:
    d = df.assign(region_b=(df["region"] == "B").astype(int))
    X = d[PREDICTORS].astype(float)
    assert len(d) >= 10 * X.shape[1]
    Xc = sm.add_constant(X)
    vif = {c: float(variance_inflation_factor(Xc.values, i)) for i, c in enumerate(Xc.columns) if c != "const"}
    flagged = [c for c, v in vif.items() if v > VIF_LIMIT]
    kept = [c for c in PREDICTORS if c not in flagged[1:]]       # keep the first of a collinear pair
    Xk = sm.add_constant(d[kept].astype(float))
    ols = sm.OLS(d["revenue"], Xk).fit()
    bp_p = float(het_breuschpagan(ols.resid, Xk)[1])
    fit = sm.OLS(d["revenue"], Xk).fit(cov_type="HC3") if bp_p < 0.05 else ols
    ci = fit.conf_int()
    return {"coef": {c: float(fit.params[c]) for c in kept},
            "ci": {c: [float(ci.loc[c, 0]), float(ci.loc[c, 1])] for c in kept},
            "vif": vif, "vif_flagged": flagged, "bp_p": bp_p, "cov_type": fit.cov_type,
            "jarque_bera_p": float(jarque_bera(fit.resid)[1]), "durbin_watson": float(durbin_watson(fit.resid)),
            "r2": float(fit.rsquared)}


def check(result: dict) -> None:
    for col, key in (("price_index", "price_index_coef"), ("discount_pct", "discount_pct_coef"),
                     ("region_b", "region_b_coef")):
        lo, hi = result["ci"][col]
        assert lo <= TRUTH[key] <= hi, (col, result["ci"][col])
    assert set(TRUTH["collinear_pair"]) <= set(result["vif_flagged"]), result["vif"]
    assert (result["bp_p"] < 0.05) is TRUTH["heteroscedastic"] and result["cov_type"] == "HC3", result


dataset = as_dataset(generate, TRUTH)
