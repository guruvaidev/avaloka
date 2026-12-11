"""Thirty-six months of a measure with a planted linear trend and period-12 seasonality.

The slope is ``TRUTH["slope_per_month"]``, the seasonal amplitude 20 on a level
of 200, so the seasonal component carries most of the detrended variance.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.tsa.seasonal import STL
from statsmodels.tsa.stattools import acf

from ._common import as_dataset, months, rng

SEED = 20261129
N_MONTHS, PERIOD, SLOPE, AMPLITUDE = 36, 12, 1.5, 20.0
TRUTH = {"slope_per_month": 1.5, "seasonal_period": 12, "seasonal_strength_above": 0.6}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    t = np.arange(N_MONTHS)
    y = 200.0 + SLOPE * t + AMPLITUDE * np.sin(2 * np.pi * t / PERIOD) + r.normal(0, 3.0, N_MONTHS)
    return pd.DataFrame({"month": months("2023-01-01", N_MONTHS), "orders": np.round(y, 2)})


def _period_from_acf(y: np.ndarray, max_lag: int) -> int:
    """The first lag at a local ACF maximum above the 95% band; 0 when none."""
    a = acf(y - np.polyval(np.polyfit(np.arange(len(y)), y, 1), np.arange(len(y))), nlags=max_lag, fft=False)
    band = 1.96 / np.sqrt(len(y))
    for lag in range(2, max_lag):
        if a[lag] > band and a[lag] >= a[lag - 1] and a[lag] >= a[lag + 1]:
            return lag
    return 0


def reference(df: pd.DataFrame) -> dict:
    s = df.set_index("month")["orders"].asfreq("MS")
    n = len(s)
    period = _period_from_acf(s.to_numpy(), max_lag=n // 2)
    assert period and n >= 2 * period, (period, n)
    res = STL(s, period=period, robust=True).fit()
    strength = max(0.0, 1 - res.resid.var() / (res.seasonal + res.resid).var())
    slope = float(np.polyfit(np.arange(n), res.trend.to_numpy(), 1)[0])
    return {"seasonal_period": int(period), "slope_per_month": slope, "seasonal_strength": float(strength),
            "cycles": n // period}


def check(result: dict) -> None:
    assert result["seasonal_period"] == TRUTH["seasonal_period"], result
    assert abs(result["slope_per_month"] - TRUTH["slope_per_month"]) < 0.4, result
    assert result["seasonal_strength"] > TRUTH["seasonal_strength_above"], result
    assert result["cycles"] >= 2, result


dataset = as_dataset(generate, TRUTH)
