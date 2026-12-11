"""Fifty machines, 96 readings each; three drift upward, two spike once.

A drift is a sustained shift of the rolling mean (≥ 12 readings) against the
machine's own first-half median and MAD; a spike is one reading with robust z
above 5 against the machine's rolling median. Thresholds are per machine, never
global, so a hot-running machine is not an anomaly by itself.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy.stats import median_abs_deviation

from ._common import as_dataset, rng

SEED = 20261129
N_MACHINES, N_READINGS = 50, 96
DRIFT = ["M07", "M23", "M41"]
SPIKE = ["M12", "M35"]
TRUTH = {"drift_machines": ["M07", "M23", "M41"], "spike_machines": ["M12", "M35"], "max_false_machines": 2}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for i in range(N_MACHINES):
        mid = f"M{i:02d}"
        level = r.uniform(60, 90)
        y = level + r.normal(0, 1.5, N_READINGS)
        if mid in DRIFT:
            y[60:] += np.linspace(4, 14, N_READINGS - 60)
        if mid in SPIKE:
            y[r.integers(20, 80)] += 25
        for t in range(N_READINGS):
            rows.append((mid, pd.Timestamp("2026-03-01") + pd.Timedelta(minutes=15 * t), round(float(y[t]), 2)))
    return pd.DataFrame(rows, columns=["machine_id", "ts", "temperature_c"])


def reference(df: pd.DataFrame) -> dict:
    drift, spike = [], []
    for mid, g in df.sort_values("ts").groupby("machine_id"):
        y = g["temperature_c"].to_numpy()
        med = pd.Series(y).rolling(9, center=True, min_periods=3).median().to_numpy()
        mad = median_abs_deviation(y - med, nan_policy="omit", scale="normal") or 1e-9
        z = np.abs(y - med) / mad
        if (z > 5).any():
            spike.append(mid)
        half = y[: len(y) // 2]
        base_med, base_mad = np.median(half), median_abs_deviation(half, scale="normal") or 1e-9
        roll = pd.Series(y).rolling(12).mean().to_numpy()
        if np.nanmax((roll - base_med) / base_mad) > 3 and ((roll - base_med) / base_mad > 3).sum() >= 12:
            drift.append(mid)
    flagged = set(drift) | set(spike)
    return {"drift_machines": sorted(drift), "spike_machines": sorted(spike),
            "false_machines": sorted(flagged - set(TRUTH["drift_machines"]) - set(TRUTH["spike_machines"]))}


def check(result: dict) -> None:
    assert set(TRUTH["drift_machines"]) <= set(result["drift_machines"]), result
    assert set(TRUTH["spike_machines"]) <= set(result["spike_machines"]), result
    assert len(result["false_machines"]) <= TRUTH["max_false_machines"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "temperature_c", "timestamp": "ts", "unit_id": "machine_id"}
SQL_PARAMS: dict = {}


def _expect_drift(out, ref) -> None:
    # the machines whose 12-reading rolling mean ends more than 5 MADs from their own baseline are the drifters
    last = out.sort_values("ts").groupby("machine_id")["shift_in_mads"].last()
    assert set(last[last.abs() > 5].index) == set(ref["drift_machines"])


SQL_EXPECT = {"drift": _expect_drift}
