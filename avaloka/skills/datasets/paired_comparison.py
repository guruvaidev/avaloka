"""120 stores measured before and after; skewed paired differences with median +2.5.

A few stores appear in only one stage so the complete-pairs guard has work to do.
The differences are exponential-shaped (skewed), so Wilcoxon must lead.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N_STORES = 120
TRUTH = {"median_difference": 2.5, "direction": "after > before", "headline_test": "wilcoxon"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    stores = np.arange(1, N_STORES + 1)
    before = r.normal(100, 15, N_STORES)
    # exponential differences, shifted so the median is exactly the planted value
    diff = r.exponential(3.0, N_STORES)
    diff = diff - np.median(diff) + TRUTH["median_difference"]
    after = before + diff
    rows = [(s, "before", round(b, 2)) for s, b in zip(stores, before)]
    rows += [(s, "after", round(a, 2)) for s, a in zip(stores, after)]
    df = pd.DataFrame(rows, columns=["store_id", "period", "weekly_sales"])
    orphan_before = pd.DataFrame({"store_id": [901, 902, 903], "period": "before", "weekly_sales": [95.0, 102.0, 88.0]})
    orphan_after = pd.DataFrame({"store_id": [904, 905], "period": "after", "weekly_sales": [110.0, 99.0]})
    return pd.concat([df, orphan_before, orphan_after], ignore_index=True).sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    stages = sorted(df["period"].unique())
    assert len(stages) == 2
    wide = df.pivot_table(index="store_id", columns="period", values="weekly_sales", aggfunc="mean")
    complete = wide.dropna()
    dropped = len(wide) - len(complete)
    assert len(complete) >= 20
    d = (complete["after"] - complete["before"]).to_numpy()
    skew = float(stats.skew(d, bias=False))
    shapiro_p = float(stats.shapiro(d).pvalue) if len(d) <= 5000 else None
    nonnormal = abs(skew) > 1 or (shapiro_p is not None and shapiro_p < 0.01)
    t = stats.ttest_rel(complete["after"], complete["before"])
    w = stats.wilcoxon(d, zero_method="wilcox")
    boot = stats.bootstrap((d,), np.median, n_resamples=2000, random_state=0, method="percentile")
    return {"pairs": int(len(complete)), "dropped_ids": int(dropped), "dropped_share": dropped / len(wide),
            "median_difference": float(np.median(d)), "mean_difference": float(d.mean()),
            "interval": [float(boot.confidence_interval.low), float(boot.confidence_interval.high)],
            "headline_test": "wilcoxon" if nonnormal else "paired_t", "paired_t_p": float(t.pvalue),
            "wilcoxon_p": float(w.pvalue), "cohens_dz": float(d.mean() / d.std(ddof=1)),
            "direction": "after > before" if np.median(d) > 0 else "after <= before"}


def check(result: dict) -> None:
    assert result["pairs"] == N_STORES and result["dropped_ids"] == 5, result
    lo, hi = result["interval"]
    assert lo <= TRUTH["median_difference"] <= hi, result
    assert result["headline_test"] == TRUTH["headline_test"] and result["wilcoxon_p"] < 0.01, result
    assert result["direction"] == TRUTH["direction"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "weekly_sales", "unit_id": "store_id", "stage": "period"}
SQL_PARAMS: dict = {}


def _expect_pair(out, ref) -> None:
    assert len(out) == ref["pairs"]
    assert abs(float((out["after"] - out["before"]).median()) - ref["median_difference"]) < 1e-9


SQL_EXPECT = {"pair": _expect_pair}
