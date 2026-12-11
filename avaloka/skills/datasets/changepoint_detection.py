"""A year of daily values with two planted level shifts, found by binary segmentation.

The search splits a segment where the sum of squared deviations falls most, and
accepts the split only when the fall exceeds a BIC penalty (sigma² · log n); no
segment may be shorter than fourteen days. The PELT primitive is planned; this
is the exact-enough method that ships today.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, days, rng

SEED = 20261129
N_DAYS, MIN_SEGMENT = 365, 14
SHIFTS = {120: 10.0, 260: -6.0}
TRUTH = {"changepoints": [120, 260], "tolerance_days": 5}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    y = 50.0 + r.normal(0, 2.0, N_DAYS)
    for day, shift in SHIFTS.items():
        y[day:] += shift
    return pd.DataFrame({"date": days("2025-01-01", N_DAYS), "throughput": np.round(y, 2)})


def _sse(x: np.ndarray) -> float:
    return float(((x - x.mean()) ** 2).sum())


def binary_segmentation(y: np.ndarray, *, min_segment: int = MIN_SEGMENT) -> list[int]:
    sigma2 = float(np.median(np.abs(np.diff(y))) / 0.6745) ** 2 / 2 or 1.0
    penalty = sigma2 * np.log(len(y))
    found: list[int] = []

    def split(lo: int, hi: int) -> None:
        seg = y[lo:hi]
        if len(seg) < 2 * min_segment:
            return
        base = _sse(seg)
        best, best_gain = -1, 0.0
        for k in range(min_segment, len(seg) - min_segment + 1):
            gain = base - _sse(seg[:k]) - _sse(seg[k:])
            if gain > best_gain:
                best, best_gain = k, gain
        if best > 0 and best_gain > penalty:
            found.append(lo + best)
            split(lo, lo + best)
            split(lo + best, hi)

    split(0, len(y))
    return sorted(found)


def reference(df: pd.DataFrame) -> dict:
    y = df.sort_values("date")["throughput"].to_numpy()
    cps = binary_segmentation(y)
    bounds = [0, *cps, len(y)]
    means = [float(y[a:b].mean()) for a, b in zip(bounds, bounds[1:])]
    return {"changepoints": cps, "segment_means": means, "min_segment": MIN_SEGMENT,
            "provisional": [c for c in cps if c >= len(y) - 7]}


def check(result: dict) -> None:
    cps = result["changepoints"]
    assert len(cps) == len(TRUTH["changepoints"]), result
    for found, planted in zip(cps, TRUTH["changepoints"]):
        assert abs(found - planted) <= TRUTH["tolerance_days"], result
    assert not result["provisional"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "throughput", "timestamp": "date"}
SQL_PARAMS: dict = {}


def _expect_regularise(out, ref) -> None:
    assert len(out) == 365


def _expect_segment(out, ref) -> None:
    # the CUSUM turns at the planted level shifts: its extreme sits near the second changepoint
    turn = int(out["cusum"].abs().idxmax())
    assert abs(turn - ref["changepoints"][-1]) <= 10 or abs(turn - ref["changepoints"][0]) <= 10


SQL_EXPECT = {"regularise": _expect_regularise, "segment": _expect_segment}
