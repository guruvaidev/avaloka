"""Two groups, a planted mean shift, skewed (log-normal) values.

Group B's mean is ``TRUTH["mean_difference"]`` above group A's; the values are
log-normal so the rank test must lead. Repeated customer ids are planted so the
duplicate-units guard has something to collapse.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N_PER_GROUP = 400
TRUTH = {"higher_group": "B", "mean_difference": 4.0, "skewed": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    base = r.lognormal(mean=2.0, sigma=0.7, size=N_PER_GROUP)
    a = base - base.mean() + 20.0                        # mean exactly 20, skewed
    b = r.lognormal(mean=2.0, sigma=0.7, size=N_PER_GROUP)
    b = b - b.mean() + 20.0 + TRUTH["mean_difference"]    # mean exactly 24
    df = pd.DataFrame({
        "customer_id": np.concatenate([r.integers(1000, 1300, N_PER_GROUP), r.integers(2000, 2300, N_PER_GROUP)]),
        "plant": ["A"] * N_PER_GROUP + ["B"] * N_PER_GROUP,
        "cycle_time_hours": np.round(np.concatenate([a, b]), 3),
    })
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    """The SKILL.md method: collapse ids, shape check, Welch + Mann-Whitney, bootstrap interval."""
    per_unit = df.groupby(["plant", "customer_id"], as_index=False)["cycle_time_hours"].mean()
    groups = {g: s["cycle_time_hours"].to_numpy() for g, s in per_unit.groupby("plant")}
    assert len(groups) == 2 and all(len(v) >= 30 for v in groups.values())
    (ga, a), (gb, b) = sorted(groups.items())
    skewed = max(abs(stats.skew(a)), abs(stats.skew(b))) > 2 or min(
        stats.shapiro(a[:5000]).pvalue, stats.shapiro(b[:5000]).pvalue) < 0.01
    welch = stats.ttest_ind(b, a, equal_var=False)
    mw = stats.mannwhitneyu(b, a, alternative="two-sided")
    boot = stats.bootstrap((b, a), lambda x, y, axis: np.mean(x, axis=axis) - np.mean(y, axis=axis),
                           n_resamples=2000, random_state=0, method="percentile")
    pooled = np.sqrt((a.var(ddof=1) + b.var(ddof=1)) / 2)
    return {
        "higher_group": gb if b.mean() > a.mean() else ga,
        "mean_difference": float(b.mean() - a.mean()),
        "interval": (float(boot.confidence_interval.low), float(boot.confidence_interval.high)),
        "headline_test": "mann_whitney" if skewed else "welch",
        "welch_p": float(welch.pvalue), "mann_whitney_p": float(mw.pvalue),
        "cohens_d": float((b.mean() - a.mean()) / pooled), "skewed": bool(skewed),
    }


def check(result: dict) -> None:
    """Assert ``result`` recovers TRUTH; raised AssertionError names what did not."""
    assert result["higher_group"] == TRUTH["higher_group"], result
    lo, hi = result["interval"]
    assert lo <= TRUTH["mean_difference"] <= hi, result
    assert result["skewed"] is TRUTH["skewed"] and result["headline_test"] == "mann_whitney", result
    assert result["mann_whitney_p"] < 0.01 and result["welch_p"] < 0.01, result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "cycle_time_hours", "dimension": "plant", "unit_id": "customer_id"}
SQL_PARAMS: dict = {}


def _expect_group_summary(out, ref) -> None:
    assert list(out["grp"]) == ["A", "B"] and (out["n"] >= 30).all()
    assert abs(out["mean"].iloc[1] - out["mean"].iloc[0] - ref["mean_difference"]) < 1.0   # row-level vs per-id means


SQL_EXPECT = {"group_summary": _expect_group_summary}
