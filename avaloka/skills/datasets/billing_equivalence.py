"""Six conditions, about 900 encounters each, means planted from 25,162 to 25,806.

The spread of means is exactly 2.6% of the lowest; charges are log-normal so the
median sits below the mean. Each encounter has two line items so the
one-row-per-encounter guard has work to do. A seventh tiny group (8 patients) is
planted to be suppressed.
"""

from __future__ import annotations

import itertools

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.weightstats import ttost_ind

from ._common import as_dataset, rng

SEED = 20261129
N_PER = 900
MEANS = {"diabetes": 25_162.0, "hypertension": 25_806.0, "asthma": 25_400.0,
         "obesity": 25_550.0, "arthritis": 25_300.0, "cancer": 25_700.0}
TRUTH = {"conditions": 6, "spread_percent": 2.6, "margin_percent": 5.0,
         "all_pairs_equivalent": True, "kruskal_significant": False}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    frames = []
    for i, (cond, mu) in enumerate(list(MEANS.items()) + [("rare_condition", 25_000.0)]):
        n = N_PER if cond in MEANS else 8
        total = r.lognormal(mean=np.log(mu) - 0.5 * 0.35 ** 2, sigma=0.35, size=n)
        total = total * (mu / total.mean())               # mean exactly the planted one
        share = r.uniform(0.3, 0.7, n)
        enc = 1_000_000 * (i + 1) + np.arange(n)
        frames.append(pd.DataFrame({"encounter_id": np.repeat(enc, 2), "condition": cond,
                                    "billing_amount": np.round(np.concatenate([total * share, total * (1 - share)]), 2)}))
    return pd.concat(frames, ignore_index=True).sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame, margin_percent: float = 5.0, min_cell: int = 11) -> dict:
    per_enc = df.groupby(["condition", "encounter_id"], as_index=False)["billing_amount"].sum()
    counts = per_enc["condition"].value_counts()
    suppressed = sorted(counts[counts < min_cell].index)
    kept = per_enc[~per_enc["condition"].isin(suppressed)]
    groups = {g: s["billing_amount"].to_numpy() for g, s in kept.groupby("condition")}
    means = {g: float(v.mean()) for g, v in groups.items()}
    pooled = float(np.mean(list(means.values())))
    margin = margin_percent / 100 * pooled
    tost = {f"{a}|{b}": float(ttost_ind(groups[a], groups[b], -margin, margin, usevar="unequal")[0])
            for a, b in itertools.combinations(sorted(groups), 2)}
    kw = stats.kruskal(*groups.values())
    lo, hi = min(means.values()), max(means.values())
    return {"conditions": len(groups), "suppressed": suppressed, "margin_percent": margin_percent, "margin": margin,
            "spread_percent": round((hi - lo) / lo * 100, 1), "means": means,
            "medians": {g: float(np.median(v)) for g, v in groups.items()},
            "all_pairs_equivalent": bool(max(tost.values()) < 0.05), "max_tost_p": max(tost.values()),
            "kruskal_p": float(kw.pvalue), "kruskal_significant": bool(kw.pvalue < 0.05)}


def check(result: dict) -> None:
    for key in ("conditions", "spread_percent", "margin_percent", "all_pairs_equivalent", "kruskal_significant"):
        assert result[key] == TRUTH[key], (key, result[key])
    assert result["suppressed"] == ["rare_condition"], result["suppressed"]
    assert all(result["medians"][g] < result["means"][g] for g in result["means"]), "charges should be right-skewed"


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "billing_amount", "dimension": "condition", "unit_id": "encounter_id"}
SQL_PARAMS: dict = {}


def _expect_summary(out, ref) -> None:
    assert len(out) >= 6 and (out["n"] > 0).all()


def _expect_suppression(out, ref) -> None:
    assert list(out["grp"]) == ["rare_condition"]


SQL_EXPECT = {"group_summary": _expect_summary, "suppression": _expect_suppression}
