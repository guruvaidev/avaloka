"""Thirty plants over 24 months. Each plant's unobserved level also drives its
overtime, so pooled OLS over-credits overtime; the within estimator does not."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ._common import as_dataset, months, rng

SEED = 20261129
N_PLANTS, N_MONTHS = 30, 24
TRUTH = {"overtime_coef": 0.4, "training_coef": -0.2, "pooled_biased": True}
REGRESSORS = ["overtime_hours", "training_hours"]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    effect = r.normal(5, 2, N_PLANTS)
    rows = []
    for m in months("2024-01-01", N_MONTHS):
        for i in range(N_PLANTS):
            overtime = 20 + 3 * effect[i] + r.normal(0, 3)
            training = r.uniform(0, 20)
            defects = effect[i] + 0.4 * overtime - 0.2 * training + r.normal(0, 1)
            rows.append((f"P{i + 1:02d}", m, round(overtime, 2), round(training, 2), round(defects, 3)))
    return pd.DataFrame(rows, columns=["plant", "month", "overtime_hours", "training_hours", "defect_rate"])


def _within(d: pd.DataFrame, cols: list[str]) -> pd.DataFrame:
    """Two-way demeaning: subtract plant and month means, add back the grand mean."""
    out = d[cols].copy()
    for c in cols:
        out[c] = (d[c] - d.groupby("plant")[c].transform("mean") - d.groupby("month")[c].transform("mean")
                  + d[c].mean())
    return out


def reference(df: pd.DataFrame) -> dict:
    cols = REGRESSORS + ["defect_rate"]
    pooled = sm.OLS(df["defect_rate"], sm.add_constant(df[REGRESSORS])).fit(
        cov_type="cluster", cov_kwds={"groups": df["plant"]})
    w = _within(df, cols)
    within = sm.OLS(w["defect_rate"], sm.add_constant(w[REGRESSORS])).fit(
        cov_type="cluster", cov_kwds={"groups": df["plant"]})
    ci = within.conf_int()
    pooled_outside = any(not (ci.loc[c, 0] <= pooled.params[c] <= ci.loc[c, 1]) for c in REGRESSORS)
    return {"within": {c: float(within.params[c]) for c in REGRESSORS},
            "within_ci": {c: [float(ci.loc[c, 0]), float(ci.loc[c, 1])] for c in REGRESSORS},
            "pooled": {c: float(pooled.params[c]) for c in REGRESSORS},
            "pooled_biased": bool(pooled_outside), "clusters": int(df["plant"].nunique()),
            "effects": ["plant", "month"]}


def check(result: dict) -> None:
    for c, key in (("overtime_hours", "overtime_coef"), ("training_hours", "training_coef")):
        lo, hi = result["within_ci"][c]
        assert lo <= TRUTH[key] <= hi, (c, result["within_ci"][c])
    assert result["pooled_biased"] is TRUTH["pooled_biased"], result["pooled"]
    assert result["clusters"] >= 20, result


dataset = as_dataset(generate, TRUTH)

ROLES = {"unit_id": "plant", "timestamp": "month", "outcome": "defect_rate", "measure": "overtime_hours"}
SQL_PARAMS: dict = {}


def _expect_shape(out, ref) -> None:
    row = out.iloc[0]
    assert int(row["units"]) == 30 and int(row["periods"]) == 24 and int(row["min_periods_per_unit"]) == 24


SQL_EXPECT = {"panel_shape": _expect_shape}
