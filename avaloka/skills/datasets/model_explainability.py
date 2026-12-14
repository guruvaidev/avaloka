"""Three features of known importance: strong monotone, weak, pure noise.

``y = 3·x1 + 0.5·x2 + noise`` with ``x3`` unrelated, so permutation importance on
the holdout must rank x1 > x2 > x3 and the partial dependence of x1 must rise.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.inspection import permutation_importance
from sklearn.model_selection import train_test_split

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
PD_POINTS, PD_PERCENTILES = 20, (5, 95)
TRUTH = {"importance_order": ["x1", "x2", "x3"], "x1_pd_sign": "positive"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    x = r.normal(size=(N, 3))
    y = 3 * x[:, 0] + 0.5 * x[:, 1] + r.normal(scale=0.5, size=N)
    df = pd.DataFrame(x, columns=["x1", "x2", "x3"]).round(4)
    df["y"] = y.round(4)
    return df


def _partial_dependence(model, X: pd.DataFrame, column: str) -> tuple[np.ndarray, np.ndarray]:
    """Partial dependence of ``column``: the mean prediction over ``X`` with the column held
    at each of ``PD_POINTS`` evenly spaced values between its 5th and 95th percentile.

    Written out rather than taken from ``sklearn.inspection.partial_dependence`` because
    that function's answer is not the same across scikit-learn versions: the grid's
    percentile rule changed between 1.9 and 1.10, and for a gradient-boosting model the
    default ``method="recursion"`` averages over the *training* nodes, not over ``X``. A
    reference whose recorded slope depends on which release pip resolved is not a reference.
    """
    grid = np.linspace(*np.percentile(X[column], PD_PERCENTILES), PD_POINTS)
    avg = np.empty(PD_POINTS)
    for i, value in enumerate(grid):
        avg[i] = model.predict(X.assign(**{column: value})).mean()
    return grid, avg


def reference(df: pd.DataFrame) -> dict:
    X, y = df[["x1", "x2", "x3"]], df["y"]
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.3, random_state=SEED)
    model = HistGradientBoostingRegressor(max_iter=100, random_state=SEED).fit(X_tr, y_tr)
    imp = permutation_importance(model, X_te, y_te, n_repeats=10, random_state=SEED)
    order = [X.columns[i] for i in np.argsort(-imp.importances_mean)]
    grid, avg = _partial_dependence(model, X_te, "x1")
    slope = float(np.polyfit(grid, avg, 1)[0])
    corr = X_tr.corr().abs().values
    np.fill_diagonal(corr, 0)
    return {"importance_order": order,
            "importances": {c: [float(m), float(s)] for c, m, s in zip(X.columns, imp.importances_mean, imp.importances_std)},
            "x1_pd_slope": slope, "x1_pd_sign": "positive" if slope > 0 else "negative",
            "max_feature_corr": float(corr.max()), "n_repeats": 10}


def check(result: dict) -> None:
    assert result["importance_order"] == TRUTH["importance_order"], result["importances"]
    assert result["x1_pd_sign"] == TRUTH["x1_pd_sign"], result
    assert result["importances"]["x3"][0] < 0.05, result["importances"]


dataset = as_dataset(generate, TRUTH)
