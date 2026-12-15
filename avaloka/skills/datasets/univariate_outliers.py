"""Two thousand log-normal expense lines with twelve planted outliers.

The outliers are eight times the median; a 1% legitimate tail (×2.5) is also
planted so an IQR rule over-flags while robust z on log values finds the twelve
with few extras. ``is_planted`` is kept in the frame for the check; a skill run
would not see it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N = 2_000
N_OUT = 12
TRUTH = {"planted_outliers": 12, "robust_z_threshold": 3.5, "max_extra_flags": 5}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    amount = r.lognormal(mean=4.5, sigma=0.5, size=N)
    median = np.median(amount)
    planted = np.zeros(N, dtype=bool)
    out_idx = r.choice(N, N_OUT, replace=False)
    amount[out_idx] = median * 8 * r.uniform(0.9, 1.3, N_OUT)
    planted[out_idx] = True
    tail_idx = r.choice(np.setdiff1d(np.arange(N), out_idx), N // 100, replace=False)
    amount[tail_idx] = median * 2.5 * r.uniform(0.9, 1.1, len(tail_idx))
    return pd.DataFrame({"line_id": np.arange(1, N + 1),
                         "category": r.choice(["travel", "meals", "software", "office"], N),
                         "amount": np.round(amount, 2), "is_planted": planted})


def reference(df: pd.DataFrame, threshold: float = 3.5) -> dict:
    x = df["amount"].to_numpy(dtype=float)
    assert len(x) >= 50
    use_log = bool((x > 0).all() and stats.skew(x) > 2)
    v = np.log(x) if use_log else x
    mad = stats.median_abs_deviation(v, scale="normal")
    z = (v - np.median(v)) / mad
    robust_flags = np.abs(z) > threshold
    q1, q3 = np.percentile(x, [25, 75])
    iqr_flags = (x > q3 + 1.5 * (q3 - q1)) | (x < q1 - 1.5 * (q3 - q1))
    flagged = df.loc[robust_flags, "line_id"].tolist()
    return {"log_scale": use_log, "robust_z_threshold": threshold, "robust_flag_count": int(robust_flags.sum()),
            "iqr_flag_count": int(iqr_flags.sum()), "flagged_ids": flagged,
            "threshold_in_units": float(np.exp(np.median(v) + threshold * mad) if use_log else np.median(v) + threshold * mad)}


def check(result: dict, df: pd.DataFrame | None = None) -> None:
    df = generate() if df is None else df
    planted = set(df.loc[df["is_planted"], "line_id"])
    flagged = set(result["flagged_ids"])
    assert planted <= flagged, planted - flagged
    assert len(flagged - planted) <= TRUTH["max_extra_flags"], flagged - planted
    assert result["robust_z_threshold"] == TRUTH["robust_z_threshold"] and result["log_scale"] is True
    assert result["iqr_flag_count"] > result["robust_flag_count"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "amount", "dimension": "category", "unit_id": "line_id"}
SQL_PARAMS: dict = {}


def _expect_listing(out, ref) -> None:
    # the raw-scale robust z lists more than the log-scale rule the method settles on; every planted id is in it
    assert set(ref["flagged_ids"]) <= set(out["line_id"].astype(int))


SQL_EXPECT = {"listing": _expect_listing}
