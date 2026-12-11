"""Four hundred days with a weekly cycle and a yearly one too weak to claim.

The weekly amplitude is 15 on noise of 4; the yearly amplitude is 3, and with
barely one cycle in 400 days it fails the three-cycle rule whatever its size.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.signal import periodogram
from statsmodels.tsa.stattools import acf

from ._common import as_dataset, days, rng

SEED = 20261129
N_DAYS = 400
TRUTH = {"dominant_period": 7, "yearly_claimed": False}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    t = np.arange(N_DAYS)
    y = (120.0 + 15.0 * np.sin(2 * np.pi * t / 7) + 3.0 * np.sin(2 * np.pi * t / 365.25)
         + r.normal(0, 4.0, N_DAYS))
    return pd.DataFrame({"date": days("2025-01-01", N_DAYS), "visits": np.round(y, 1)})


def reference(df: pd.DataFrame) -> dict:
    y = df.sort_values("date")["visits"].to_numpy()
    y = y - y.mean()
    n = len(y)
    max_claimable = n // 3                       # a period needs three full cycles
    freqs, power = periodogram(y)
    freqs, power = freqs[1:], power[1:]          # drop the zero frequency
    mask = 1 / freqs <= max_claimable
    peak_period = int(round(1 / freqs[mask][np.argmax(power[mask])]))
    a = acf(y, nlags=max_claimable, fft=True)
    band = 1.96 / np.sqrt(n)
    acf_peaks = [lag for lag in range(2, max_claimable) if a[lag] > band and a[lag] >= a[lag - 1] and a[lag] >= a[lag + 1]]
    acf_period = min(acf_peaks) if acf_peaks else 0
    agree = acf_period and abs(acf_period - peak_period) <= 1
    yearly_power_rank = int((power > power[np.argmin(np.abs(1 / freqs - 365))]).sum())
    return {"dominant_period": int(peak_period) if agree else 0, "acf_period": int(acf_period),
            "periodogram_period": peak_period, "cycles": n // peak_period if peak_period else 0,
            "yearly_claimed": bool(365 <= max_claimable), "yearly_power_rank": yearly_power_rank}


def check(result: dict) -> None:
    assert result["dominant_period"] == TRUTH["dominant_period"], result
    assert result["acf_period"] == result["periodogram_period"] == 7, result
    assert result["cycles"] >= 3, result
    assert result["yearly_claimed"] is TRUTH["yearly_claimed"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "visits", "timestamp": "date"}
SQL_PARAMS: dict = {}


def _expect_regularise(out, ref) -> None:
    assert len(out) == 400 and out["period"].is_monotonic_increasing


SQL_EXPECT = {"regularise": _expect_regularise}
