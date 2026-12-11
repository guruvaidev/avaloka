"""A heavy-tailed measure shifted to mean exactly 50; a planted p90/median ratio.

Log-normal values are rescaled so that the sample mean is 50.0 and the ratio of
the 90th percentile to the median is 3.0; both bootstrap intervals must cover them.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from avaloka.statistics.core import analytic_mean_interval, bootstrap_mean_interval

from ._common import as_dataset, rng

SEED = 20261129
N = 600
TRUTH = {"mean": 50.0, "p90_over_median": 3.0, "width_ratio_range": [0.8, 1.25]}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    v = r.lognormal(mean=3.0, sigma=0.8, size=N)
    # affine rescale so p90/median is exactly 3 and the mean is exactly 50
    med, p90 = np.quantile(v, 0.5), np.quantile(v, 0.9)
    a = (TRUTH["p90_over_median"] - 1) * 1.0 / (p90 - med)         # scale so p90 - med = 2 units
    b = 1.0 - a * med                                                # shift so median = 1 unit
    u = a * v + b                                                    # p90 = 3, median = 1
    u = u * (TRUTH["mean"] / u.mean())                               # ratio preserved, mean = 50
    return pd.DataFrame({"order_id": np.arange(1, N + 1), "order_value": np.round(u, 4)})


def _ratio(x, axis=-1):
    return np.quantile(x, 0.9, axis=axis) / np.quantile(x, 0.5, axis=axis)


def reference(df: pd.DataFrame) -> dict:
    v = df["order_value"].to_numpy(dtype=float)
    v = v[np.isfinite(v)]
    assert len(v) >= 30
    skew = float(stats.skew(v, bias=False))
    boot = bootstrap_mean_interval(v, confidence=0.95, resamples=2000, seed=0)
    analytic = analytic_mean_interval(v, confidence=0.95)
    ratio_ci = stats.bootstrap((v,), _ratio, n_resamples=2000, random_state=0, method="BCa", vectorized=True)
    median_ci = stats.bootstrap((v,), np.median, n_resamples=2000, random_state=0, method="BCa")
    return {"n": int(len(v)), "skewness": skew, "mean": float(v.mean()),
            "mean_interval": [boot[0], boot[1]], "analytic_interval": [analytic[0], analytic[1]],
            "width_ratio": (boot[1] - boot[0]) / (analytic[1] - analytic[0]),
            "median": float(np.median(v)),
            "median_interval": [float(median_ci.confidence_interval.low), float(median_ci.confidence_interval.high)],
            "p90_over_median": float(_ratio(v)),
            "ratio_interval": [float(ratio_ci.confidence_interval.low), float(ratio_ci.confidence_interval.high)],
            "method_for_ratio": "BCa" if skew > 1 else "percentile", "resamples": 2000, "seed": 0}


def check(result: dict) -> None:
    lo, hi = result["mean_interval"]
    assert lo <= TRUTH["mean"] <= hi, result
    lo, hi = result["ratio_interval"]
    assert lo <= TRUTH["p90_over_median"] <= hi, result
    wlo, whi = TRUTH["width_ratio_range"]
    assert wlo <= result["width_ratio"] <= whi, result
    assert result["method_for_ratio"] == "BCa" and result["resamples"] >= 2000, result
    assert abs(result["mean"] - TRUTH["mean"]) < 1e-3 and abs(result["p90_over_median"] - 3.0) < 1e-3, result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "order_value", "unit_id": "order_id"}
SQL_PARAMS: dict = {}


def _expect_statistic(out, ref) -> None:
    assert int(out["n"].iloc[0]) == ref["n"]
    assert abs(float(out["mean"].iloc[0]) - ref["mean"]) < 1e-6
    assert abs(float(out["p90_over_median"].iloc[0]) - ref["p90_over_median"]) < 1e-6


SQL_EXPECT = {"statistic": _expect_statistic}
