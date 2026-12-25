"""Five plants with equal variance; plant P3 runs ``TRUTH["shift"]`` higher.

Tukey HSD must flag exactly the four pairs that include P3 and no other pair.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multicomp import pairwise_tukeyhsd

from ._common import as_dataset, rng

SEED = 20261129
PLANTS = ["P1", "P2", "P3", "P4", "P5"]
N_PER_PLANT = 120
TRUTH = {"odd_group": "P3", "shift": 3.0, "significant_pairs": 4}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    frames = []
    for p in PLANTS:
        mean = 12.0 + (TRUTH["shift"] if p == TRUTH["odd_group"] else 0.0)
        frames.append(pd.DataFrame({"plant": p, "defect_rate": np.round(r.normal(mean, 2.5, N_PER_PLANT), 3)}))
    df = pd.concat(frames, ignore_index=True)
    df.insert(0, "batch_id", np.arange(1, len(df) + 1))
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    counts = df.groupby("plant")["defect_rate"].count()
    kept = counts[counts >= 20].index
    d = df[df["plant"].isin(kept)]
    groups = [g["defect_rate"].to_numpy() for _, g in d.groupby("plant")]
    assert len(groups) >= 3
    levene_p = float(stats.levene(*groups, center="median").pvalue)
    f = stats.f_oneway(*groups)
    h = stats.kruskal(*groups)
    k, n = len(groups), len(d)
    grand = d["defect_rate"].mean()
    ss_between = sum(len(g) * (g.mean() - grand) ** 2 for g in groups)
    ss_within = sum(((g - g.mean()) ** 2).sum() for g in groups)
    ms_within = ss_within / (n - k)
    omega2 = float((ss_between - (k - 1) * ms_within) / (ss_between + ss_within + ms_within))
    tk = pairwise_tukeyhsd(d["defect_rate"], d["plant"], alpha=0.05)
    pairs = [(a, b, bool(rej), float(md)) for a, b, rej, md in
             zip(tk._multicomp.pairindices[0], tk._multicomp.pairindices[1], tk.reject, tk.meandiffs)]
    names = list(tk.groupsunique)
    sig = [(names[a], names[b], md) for a, b, rej, md in pairs if rej]
    involvement = pd.Series([x for a, b, _ in sig for x in (a, b)]).value_counts()
    return {"leading_test": "kruskal" if levene_p < 0.01 else "anova", "levene_p": levene_p,
            "anova_p": float(f.pvalue), "kruskal_p": float(h.pvalue), "omega_squared": omega2,
            "significant_pairs": len(sig), "pairs": sig,
            "odd_group": str(involvement.idxmax()) if len(sig) else None, "excluded_groups": sorted(set(counts.index) - set(kept))}


def check(result: dict) -> None:
    assert result["leading_test"] == "anova" and result["anova_p"] < 0.001, result
    assert result["significant_pairs"] == TRUTH["significant_pairs"], result
    assert result["odd_group"] == TRUTH["odd_group"], result
    assert all(TRUTH["odd_group"] in (a, b) for a, b, _ in result["pairs"]), result
    for a, b, md in result["pairs"]:
        signed = md if b == TRUTH["odd_group"] else -md
        assert abs(signed - TRUTH["shift"]) < 1.0, result
    assert 0.1 < result["omega_squared"] < 0.5 and result["excluded_groups"] == [], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "defect_rate", "dimension": "plant", "unit_id": "batch_id"}
SQL_PARAMS: dict = {}


def _expect_group_summary(out, ref) -> None:
    assert len(out) == 5 and (out["n"] >= 20).all()
    assert out.set_index("grp")["mean"].idxmax() == ref["odd_group"]


SQL_EXPECT = {"group_summary": _expect_group_summary}
