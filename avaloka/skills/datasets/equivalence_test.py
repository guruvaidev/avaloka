"""Six conditions whose mean billing is planted within 0.8% of each other.

Means are set exactly (25,400 ± up to 100) with a 4,000 standard deviation, so
at ±3% (≈762) the TOST rejects non-equivalence for every pair while the
classical t-test on the widest pair is not significant.
"""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.weightstats import DescrStatsW, ttost_ind

from ._common import as_dataset, rng

SEED = 20261129
N_PER_GROUP = 600
MEANS = {"hypertension": 25_300.0, "diabetes": 25_500.0, "asthma": 25_400.0,
         "arthritis": 25_350.0, "obesity": 25_450.0, "cancer": 25_380.0}
SD = 4_000.0
TRUTH = {"margin_percent": 3.0, "spread_percent": 0.8, "equivalent": True, "classical_significant": False}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    frames = []
    for i, (cond, mu) in enumerate(MEANS.items()):
        x = r.normal(0, SD, N_PER_GROUP)
        x = x - x.mean() + mu                   # the group mean is exactly the planted one
        frames.append(pd.DataFrame({"patient_id": 100_000 * (i + 1) + np.arange(N_PER_GROUP),
                                    "condition": cond, "billing_amount": np.round(x, 2)}))
    return pd.concat(frames, ignore_index=True).sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame, margin_percent: float = 3.0) -> dict:
    per_unit = df.groupby(["condition", "patient_id"], as_index=False)["billing_amount"].mean()
    groups = {g: s["billing_amount"].to_numpy() for g, s in per_unit.groupby("condition")}
    assert all(len(v) >= 30 for v in groups.values())
    means = {g: float(v.mean()) for g, v in groups.items()}
    pooled_mean = float(np.mean(list(means.values())))
    margin = margin_percent / 100 * pooled_mean
    lo_g, hi_g = min(means, key=means.get), max(means, key=means.get)
    pairs = {}
    for a, b in itertools.combinations(sorted(groups), 2):
        p, _, _ = ttost_ind(groups[a], groups[b], -margin, margin, usevar="unequal")
        pairs[f"{a}|{b}"] = float(p)
    head_p = pairs[f"{min(lo_g, hi_g)}|{max(lo_g, hi_g)}"]
    classical = stats.ttest_ind(groups[hi_g], groups[lo_g], equal_var=False)
    ci = DescrStatsW(groups[hi_g]).get_compare(DescrStatsW(groups[lo_g])).tconfint_diff(alpha=0.10, usevar="unequal")
    spread = (means[hi_g] - means[lo_g]) / pooled_mean * 100
    return {"margin_percent": margin_percent, "margin": margin, "spread_percent": round(float(spread), 1),
            "headline_pair": [lo_g, hi_g], "tost_p": head_p, "equivalent": bool(max(pairs.values()) < 0.05),
            "classical_p": float(classical.pvalue), "classical_significant": bool(classical.pvalue < 0.05),
            "interval_90": [float(ci[0]), float(ci[1])], "pairwise_tost_p": pairs}


def check(result: dict) -> None:
    assert result["margin_percent"] == TRUTH["margin_percent"]
    assert result["spread_percent"] == TRUTH["spread_percent"], result
    assert result["equivalent"] is TRUTH["equivalent"] and result["tost_p"] < 0.05, result
    assert result["classical_significant"] is TRUTH["classical_significant"], result
    lo, hi = result["interval_90"]
    assert -result["margin"] < lo and hi < result["margin"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "billing_amount", "dimension": "condition", "unit_id": "patient_id"}
SQL_PARAMS: dict = {}


def _expect_group_summary(out, ref) -> None:
    assert len(out) == 6
    spread = (out["mean"].max() - out["mean"].min()) / out["mean"].mean() * 100
    assert abs(spread - ref["spread_percent"]) < 0.15


SQL_EXPECT = {"group_summary": _expect_group_summary}
