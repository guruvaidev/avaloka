"""Twenty SKUs over 52 weeks; weekly price noise around each SKU's list price,
a yearly seasonal cycle in demand, and a planted elasticity of −1.5."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ._common import as_dataset, rng

SEED = 20261129
N_SKUS, N_WEEKS = 20, 52
TRUTH = {"elasticity": -1.5, "elastic": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    list_price = r.uniform(5, 50, N_SKUS)
    base_units = r.uniform(50, 400, N_SKUS)
    rows = []
    for w in range(1, N_WEEKS + 1):
        season = 0.2 * np.sin(2 * np.pi * w / 52)
        for i in range(N_SKUS):
            dlp = r.normal(0, 0.15)
            units = np.exp(np.log(base_units[i]) + season - 1.5 * dlp + r.normal(0, 0.2))
            rows.append((f"SKU{i + 1:03d}", w, round(list_price[i] * np.exp(dlp), 2), int(round(units))))
    return pd.DataFrame(rows, columns=["sku", "week", "price", "units"])


def reference(df: pd.DataFrame) -> dict:
    d = df[(df["price"] > 0) & (df["units"] > 0)]
    dropped = int(len(df) - len(d))
    X = pd.concat([np.log(d["price"]).rename("log_price"),
                   pd.get_dummies(d["sku"], prefix="sku", drop_first=True, dtype=float),
                   pd.get_dummies(d["week"], prefix="wk", drop_first=True, dtype=float)], axis=1)
    fit = sm.OLS(np.log(d["units"]), sm.add_constant(X)).fit(cov_type="cluster", cov_kwds={"groups": d["sku"]})
    ci = fit.conf_int().loc["log_price"]
    e = float(fit.params["log_price"])
    return {"elasticity": e, "ci": [float(ci[0]), float(ci[1])], "elastic": abs(e) > 1, "rows_dropped": dropped,
            "fixed_effects": ["sku", "week"], "wording": "associational"}


def check(result: dict) -> None:
    lo, hi = result["ci"]
    assert lo <= TRUTH["elasticity"] <= hi, result
    assert result["elastic"] is TRUTH["elastic"] and hi < -1, result


dataset = as_dataset(generate, TRUTH)

ROLES = {"measure": "price", "outcome": "units", "unit_id": "sku", "timestamp": "week"}
SQL_PARAMS: dict = {}


def _expect_positivity(out, ref) -> None:
    assert int(out["dropped"].iloc[0]) == 0 and int(out["kept"].iloc[0]) == len(generate())


SQL_EXPECT = {"positivity": _expect_positivity}
