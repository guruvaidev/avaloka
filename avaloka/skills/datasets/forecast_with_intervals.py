"""Sixty months with trend and period-12 seasonality; the last six are the holdout.

Additive Holt-Winters is run over the first 54, a seasonal-naive forecast is the
baseline, and the 90% interval comes from split-conformal residuals of a
one-step backtest on the training tail, not from the model's own formula.

The smoothing weights are fixed and the initial states are the closed-form
heuristic ones, so nothing is optimised. Estimating both numerically means 17
parameters on 42 to 54 points; the optimiser then stops at different places on
different platforms, and a 1e-10 relative change in the data moved the interval
width by about 9%.
"""

from __future__ import annotations

import warnings

import numpy as np
import pandas as pd
from statsmodels.tsa.holtwinters import ExponentialSmoothing

from avaloka.uncertainty.conformal import split_conformal_regression

from ._common import as_dataset, months, rng

SEED = 20261129
N_MONTHS, HORIZON, PERIOD = 60, 6, 12
TARGET_COVERAGE = 0.9
#: Months of one-step backtest whose residuals calibrate the interval.
CALIBRATION = 12
#: Low weights: the level adapts over a few periods, the trend and season slowly.
SMOOTHING = {"smoothing_level": 0.2, "smoothing_trend": 0.05, "smoothing_seasonal": 0.1}
TRUTH = {"holdout_mape_below": 0.06, "coverage_at_least": 0.8, "beats_seasonal_naive": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    t = np.arange(N_MONTHS)
    y = 500.0 + 4.0 * t + 60.0 * np.sin(2 * np.pi * t / PERIOD) + r.normal(0, 12.0, N_MONTHS)
    return pd.DataFrame({"month": months("2021-01-01", N_MONTHS), "signups": np.round(y, 1)})


def _fit(train: pd.Series):
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        model = ExponentialSmoothing(train, trend="add", seasonal="add", seasonal_periods=PERIOD,
                                     initialization_method="heuristic")
        return model.fit(**SMOOTHING, optimized=False)


def _calibration(train: pd.Series) -> tuple[np.ndarray, np.ndarray]:
    """Actuals and one-step forecasts for the last CALIBRATION training months, each
    forecast made from the months before it only."""
    cal_y, cal_pred = [], []
    for k in range(CALIBRATION, 0, -1):
        cut = len(train) - k
        cal_pred.append(float(_fit(train.iloc[:cut]).forecast(1).iloc[0]))
        cal_y.append(float(train.iloc[cut]))
    return np.array(cal_y), np.array(cal_pred)


def reference(df: pd.DataFrame) -> dict:
    s = df.set_index("month")["signups"].asfreq("MS")
    assert HORIZON <= len(s) // 3 and len(s) - HORIZON >= 3 * PERIOD
    train, test = s.iloc[:-HORIZON], s.iloc[-HORIZON:]
    naive = train.iloc[-PERIOD:-PERIOD + HORIZON].to_numpy()
    point = _fit(train).forecast(HORIZON).to_numpy()
    cal_y, cal_pred = _calibration(train)
    conf = split_conformal_regression(cal_y, cal_pred, point, target_coverage=TARGET_COVERAGE,
                                      test_y=test.to_numpy())
    mape = float(np.mean(np.abs(point - test.to_numpy()) / test.to_numpy()))
    naive_mape = float(np.mean(np.abs(naive - test.to_numpy()) / test.to_numpy()))
    return {"holdout_mape": mape, "naive_mape": naive_mape, "beats_seasonal_naive": mape < naive_mape,
            "coverage": conf.empirical_coverage, "interval_width": conf.efficiency, "horizon": HORIZON,
            "target_coverage": conf.target_coverage, "calibration_size": len(cal_y),
            "calibration_mae": float(np.mean(np.abs(cal_y - cal_pred)))}


def check(result: dict) -> None:
    assert result["holdout_mape"] < TRUTH["holdout_mape_below"], result
    assert result["coverage"] >= TRUTH["coverage_at_least"], result
    assert result["beats_seasonal_naive"] is TRUTH["beats_seasonal_naive"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "signups", "timestamp": "month"}
SQL_PARAMS: dict = {}


def _expect_naive(out, ref) -> None:
    assert out["seasonal_naive"].isna().sum() == 12 and len(out) == 60
    tail = out.tail(ref["horizon"])
    mape = float((abs(tail["actual"] - tail["seasonal_naive"]) / tail["actual"]).mean())
    assert abs(mape - ref["naive_mape"]) < 1e-9


SQL_EXPECT = {"naive": _expect_naive}
