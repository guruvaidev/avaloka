"""Forty metrics measured in two plants; three carry a real shift.

Each metric is 80 rows per plant, standard normal, with ``m07``, ``m19`` and
``m33`` shifted by 0.9 standard deviations. Raw testing at 0.05 should over-call;
Benjamini-Hochberg at 0.05 must recover exactly the three.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

from ._common import as_dataset, rng

SEED = 20261129
N_METRICS, N_PER_GROUP, SHIFT = 40, 80, 0.9
TRUTH = {"family_size": 40, "true_shifts": ["m07", "m19", "m33"], "raw_calls_at_least": 4,
         "bh_recovers_exactly_truth": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for k in range(1, N_METRICS + 1):
        name = f"m{k:02d}"
        shift = SHIFT if name in TRUTH["true_shifts"] else 0.0
        a = r.normal(0, 1, N_PER_GROUP)
        b = r.normal(shift, 1, N_PER_GROUP)
        rows += [(name, "A", round(x, 4)) for x in a] + [(name, "B", round(x, 4)) for x in b]
    df = pd.DataFrame(rows, columns=["metric_name", "plant", "metric_value"])
    df.insert(0, "row_id", np.arange(1, len(df) + 1))
    return df


def reference(df: pd.DataFrame, alpha: float = 0.05) -> dict:
    family = sorted(df["metric_name"].unique())
    tests = []
    for m in family:
        sub = df[df["metric_name"] == m]
        a = sub.loc[sub["plant"] == "A", "metric_value"].to_numpy()
        b = sub.loc[sub["plant"] == "B", "metric_value"].to_numpy()
        if min(len(a), len(b)) < 30:
            tests.append((m, None, None))
            continue
        p = float(stats.ttest_ind(b, a, equal_var=False).pvalue)
        d = float((b.mean() - a.mean()) / np.sqrt((a.var(ddof=1) + b.var(ddof=1)) / 2))
        tests.append((m, p, d))
    tested = [(m, p, d) for m, p, d in tests if p is not None]
    raw_p = np.array([p for _, p, _ in tested])
    bh = multipletests(raw_p, alpha=alpha, method="fdr_bh")[0]
    bonf = multipletests(raw_p, alpha=alpha, method="bonferroni")[0]
    names = [m for m, _, _ in tested]
    return {"family_size": len(family), "tested": len(tested),
            "raw_calls": sorted(n for n, p in zip(names, raw_p) if p < alpha),
            "bh_calls": sorted(n for n, r in zip(names, bh) if r),
            "bonferroni_calls": sorted(n for n, r in zip(names, bonf) if r),
            "expected_chance_calls": alpha * len(tested),
            "effects": {m: d for m, _, d in tested}}


def check(result: dict) -> None:
    assert result["family_size"] == TRUTH["family_size"] and result["tested"] == TRUTH["family_size"], result
    assert len(result["raw_calls"]) >= TRUTH["raw_calls_at_least"], result
    assert set(TRUTH["true_shifts"]) <= set(result["raw_calls"]), result
    assert (result["bh_calls"] == TRUTH["true_shifts"]) is TRUTH["bh_recovers_exactly_truth"], result
    assert set(result["bonferroni_calls"]) <= set(TRUTH["true_shifts"]), result
    assert all(result["effects"][m] > 0.5 for m in TRUTH["true_shifts"]), result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"dimension": "plant", "measure": "metric_value", "item": "metric_name", "unit_id": "row_id"}
SQL_PARAMS: dict = {}


def _expect_family(out, ref) -> None:
    assert len(out) == ref["family_size"] and int(out["family_size"].iloc[0]) == ref["family_size"]
    assert (out["groups"] == 2).all()


SQL_EXPECT = {"family": _expect_family}
