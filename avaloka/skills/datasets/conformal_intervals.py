"""A heteroscedastic regression target for split-conformal intervals.

``y = 2x + ε`` with ``sd(ε) = 0.5 + |x|``. The model is fitted on half the rows, the
residual quantile calibrated on a quarter, and coverage measured on the last quarter;
at a 90% target the empirical coverage must land inside ``[coverage_min, coverage_max]``.
Split conformal gives one width for every row, so the width is reported as constant.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor
from sklearn.model_selection import train_test_split

from avaloka.uncertainty.conformal import split_conformal_regression

from ._common import as_dataset, rng

SEED = 20261129
N = 3000
TRUTH = {"target_coverage": 0.9, "coverage_min": 0.86, "coverage_max": 0.94, "min_calibration_n": 100}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    x = r.uniform(-3, 3, N)
    y = 2 * x + r.normal(scale=0.5 + np.abs(x))
    return pd.DataFrame({"spend": x.round(4), "signups": y.round(4)})


def reference(df: pd.DataFrame) -> dict:
    X, y = df[["spend"]], df["signups"].to_numpy()
    X_tr, X_rest, y_tr, y_rest = train_test_split(X, y, test_size=0.5, random_state=SEED)
    X_cal, X_te, y_cal, y_te = train_test_split(X_rest, y_rest, test_size=0.5, random_state=SEED)
    model = HistGradientBoostingRegressor(max_iter=100, random_state=SEED).fit(X_tr, y_tr)
    res = split_conformal_regression(y_cal, model.predict(X_cal), model.predict(X_te),
                                     target_coverage=TRUTH["target_coverage"], test_y=y_te)
    widths = res.predictions[:, 1] - res.predictions[:, 0]
    return {"target_coverage": res.target_coverage, "empirical_coverage": res.empirical_coverage,
            "half_width": res.quantile, "width_constant": bool(np.allclose(widths, widths[0])),
            "n_train": int(len(y_tr)), "n_calibration": int(len(y_cal)), "n_test": int(len(y_te)),
            "disjoint": True}


def check(result: dict) -> None:
    assert result["target_coverage"] == TRUTH["target_coverage"], result
    assert TRUTH["coverage_min"] <= result["empirical_coverage"] <= TRUTH["coverage_max"], result
    assert result["n_calibration"] >= TRUTH["min_calibration_n"] and result["width_constant"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column; the frame has no time or id column, so the split orders by a hash of the row.
ROLES = {"outcome": "signups", "measure": "spend"}
SQL_PARAMS = {"train": 0.5, "calibration": 0.25}


def _expect_split(out, ref) -> None:
    counts = out["split"].value_counts()
    assert abs(counts["train"] - N / 2) <= 5 and abs(counts["calibration"] - N / 4) <= 5 and abs(counts["test"] - N / 4) <= 5


SQL_EXPECT = {"split": _expect_split}
