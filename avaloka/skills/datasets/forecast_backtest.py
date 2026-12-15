"""A seasonal random walk, where seasonal-naive is the optimal forecast.

Each month is last year's same month plus noise, so copying last year cannot be
beaten in expectation and Holt-Winters' estimated trend and smoothing only add
error. Eight rolling origins, each forecasting the next 12 months, MAE and MASE
per fold; the winner is decided on the median fold.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from sklearn.metrics import mean_absolute_error
from sklearn.model_selection import TimeSeriesSplit
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from ._common import as_dataset, months, rng

SEED = 20261129
N_MONTHS, PERIOD, HORIZON, ORIGINS = 120, 12, 12, 8
TRUTH = {"winner": "seasonal_naive", "ets_loses_at_least": 6, "origins": 8}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    t = np.arange(N_MONTHS)
    y = np.zeros(N_MONTHS)
    y[:PERIOD] = 400.0 + 80.0 * np.sin(2 * np.pi * t[:PERIOD] / PERIOD)
    for i in range(PERIOD, N_MONTHS):
        y[i] = y[i - PERIOD] + r.normal(0, 30.0)
    return pd.DataFrame({"month": months("2016-01-01", N_MONTHS), "units": np.round(y, 1)})


def reference(df: pd.DataFrame) -> dict:
    s = df.set_index("month")["units"].asfreq("MS")
    splitter = TimeSeriesSplit(n_splits=ORIGINS, test_size=HORIZON)
    folds = []
    for train_idx, test_idx in splitter.split(s):
        train, test = s.iloc[train_idx], s.iloc[test_idx]
        naive = np.tile(train.iloc[-PERIOD:].to_numpy(), 2)[:HORIZON]
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            ets = ExponentialSmoothing(train, trend="add", seasonal="add", seasonal_periods=PERIOD).fit().forecast(HORIZON)
        scale = np.mean(np.abs(train.to_numpy()[PERIOD:] - train.to_numpy()[:-PERIOD]))
        mae_n, mae_e = mean_absolute_error(test, naive), mean_absolute_error(test, ets.to_numpy())
        folds.append({"naive_mae": mae_n, "ets_mae": mae_e, "naive_mase": mae_n / scale, "ets_mase": mae_e / scale})
    f = pd.DataFrame(folds)
    ets_loses = int((f["ets_mae"] > f["naive_mae"]).sum())
    winner = "seasonal_naive" if f["naive_mase"].median() <= f["ets_mase"].median() else "ets"
    return {"winner": winner, "ets_loses": ets_loses, "origins": len(f),
            "median_mase": {"seasonal_naive": float(f["naive_mase"].median()), "ets": float(f["ets_mase"].median())}}


def check(result: dict) -> None:
    assert result["origins"] == TRUTH["origins"] >= 5, result
    assert result["winner"] == TRUTH["winner"], result
    assert result["ets_loses"] >= TRUTH["ets_loses_at_least"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "units", "timestamp": "month"}
SQL_PARAMS: dict = {}


def _expect_naive(out, ref) -> None:
    assert out["seasonal_naive"].isna().sum() == 12 and len(out) == 120


SQL_EXPECT = {"naive": _expect_naive}
