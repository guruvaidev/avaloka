"""A smooth non-linear target the median baseline cannot follow.

``y = 3·sin(x1) + x2² + noise``; the median-of-training baseline's MAE is the bar,
and a boosted model must come in under ``TRUTH["max_mae_ratio"]`` of it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.dummy import DummyRegressor
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.metrics import mean_absolute_error, mean_squared_error, r2_score
from sklearn.model_selection import train_test_split

from ._common import as_dataset, rng

SEED = 20261129
N = 2500
TRUTH = {"max_mae_ratio": 0.6, "r2_min": 0.7, "r2_max": 1.0}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    x1, x2, x3 = r.uniform(-3, 3, N), r.normal(size=N), r.normal(size=N)
    y = 3 * np.sin(x1) + x2 ** 2 + r.normal(scale=0.5, size=N)
    return pd.DataFrame({"price_index": x1.round(4), "promo_depth": x2.round(4), "noise": x3.round(4),
                         "units": y.round(4)})


def reference(df: pd.DataFrame) -> dict:
    X, y = df.drop(columns=["units"]), df["units"]
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.25, random_state=SEED)
    base = DummyRegressor(strategy="median").fit(X_tr, y_tr)
    model = HistGradientBoostingRegressor(max_iter=150, random_state=SEED).fit(X_tr, y_tr)
    bp, mp = base.predict(X_te), model.predict(X_te)
    resid = y_te.to_numpy() - mp
    return {
        "baseline_mae": float(mean_absolute_error(y_te, bp)),
        "model_mae": float(mean_absolute_error(y_te, mp)),
        "model_rmse": float(np.sqrt(mean_squared_error(y_te, mp))),
        "model_r2": float(r2_score(y_te, mp)),
        "resid_vs_fitted_corr": float(abs(np.corrcoef(resid, mp)[0, 1])),
        "n_holdout": int(len(y_te)), "seed": SEED,
    }


def check(result: dict) -> None:
    assert result["model_mae"] <= TRUTH["max_mae_ratio"] * result["baseline_mae"], result
    assert TRUTH["r2_min"] <= result["model_r2"] <= TRUTH["r2_max"], result
    assert result["resid_vs_fitted_corr"] < 0.2, result


dataset = as_dataset(generate, TRUTH)
