"""Forty-two months of net cash with a yearly pattern and a fixed monthly payroll.

The series to forecast has a level of 500, a gentle trend and a 12-month seasonal
cycle of amplitude 80 plus small noise; payroll is a committed −120 every month and
is carried in its own column. The last six months are the holdout.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from ._common import as_dataset, months, rng

SEED = 20261129
TRUTH = {"payroll_per_month": -120.0, "seasonal_period": 12, "holdout_months": 6}
N_MONTHS = 42


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    t = np.arange(N_MONTHS)
    operating = 500 + 2.0 * t + 80 * np.sin(2 * np.pi * t / 12) + r.normal(0, 6, N_MONTHS)
    return pd.DataFrame({"month": months("2024-01-01", N_MONTHS), "operating_cash": np.round(operating, 2),
                         "payroll": TRUTH["payroll_per_month"], "currency": "USD"})


def _ets(y: np.ndarray):
    return ExponentialSmoothing(y, trend="add", seasonal="add", seasonal_periods=TRUTH["seasonal_period"],
                                initialization_method="estimated").fit()


def reference(df: pd.DataFrame) -> dict:
    assert df["currency"].nunique() == 1
    h, p = TRUTH["holdout_months"], TRUTH["seasonal_period"]
    y = df["operating_cash"].to_numpy()
    train, test = y[:-h], y[-h:]
    assert len(train) >= 24, "a seasonal model needs 24 months"
    # rolling-origin residuals per horizon, from origins inside the training window
    origins = range(24, len(train))
    resid = {k: [] for k in range(1, h + 1)}
    for o in origins:
        fc = _ets(train[:o]).forecast(min(h, len(train) - o))
        for k, (f, a) in enumerate(zip(fc, train[o:o + len(fc)]), 1):
            resid[k].append(a - f)
    fc = _ets(train).forecast(h)
    width = np.array([np.quantile(np.abs(resid[k]), 0.8) if resid[k] else np.nan for k in range(1, h + 1)])
    lo, hi = fc - width, fc + width
    naive = train[-p:][:h]
    mape = float(np.mean(np.abs(test - fc) / np.abs(test)))
    mape_naive = float(np.mean(np.abs(test - naive) / np.abs(test)))
    payroll = df["payroll"].to_numpy()[-h:]
    return {"mape": mape, "mape_naive": mape_naive, "coverage": int(((test >= lo) & (test <= hi)).sum()),
            "forecast_total": [float(v) for v in fc + payroll], "committed": [float(v) for v in payroll],
            "model_part": [float(v) for v in fc], "history_months": int(len(train))}


def check(result: dict) -> None:
    assert result["mape"] < 0.10 and result["mape"] < result["mape_naive"], result
    assert result["coverage"] >= 4, result
    assert all(abs(t - (m + c)) < 1e-9 for t, m, c in zip(result["forecast_total"], result["model_part"], result["committed"])), result
    assert all(c == TRUTH["payroll_per_month"] for c in result["committed"]), result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``measure`` is many and
#: operating_cash binds the placeholder, payroll is named as the committed line.
ROLES = {"timestamp": "month", "measure": "operating_cash", "dimension": "currency"}
SQL_PARAMS = {"horizon": TRUTH["holdout_months"]}


def _expect_add_committed(out, ref) -> None:
    assert len(out) == TRUTH["holdout_months"] and list(out["committed"]) == ref["committed"]


def _expect_split(out, ref) -> None:
    assert (out["committed"] == TRUTH["payroll_per_month"]).all() and len(out) == 42


SQL_EXPECT = {"add_committed": _expect_add_committed, "split_committed": _expect_split}
