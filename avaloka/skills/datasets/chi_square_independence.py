"""Deals by source (4 levels) and outcome (3 levels); Partner deals win more.

Three sources share one outcome mix; Partner shifts probability from lost to won,
so the Partner/won cell has the largest standardised residual.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N = 1500
SOURCES = ["Inbound", "Outbound", "Partner", "Event"]
OUTCOMES = ["won", "lost", "open"]
BASE = np.array([0.30, 0.50, 0.20])
PARTNER = np.array([0.50, 0.30, 0.20])
TRUTH = {"associated": True, "strongest_cell": ["Partner", "won"], "cramers_v_range": [0.1, 0.3]}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    source = r.choice(SOURCES, size=N, p=[0.35, 0.3, 0.2, 0.15])
    outcome = np.array([r.choice(OUTCOMES, p=PARTNER if s == "Partner" else BASE) for s in source])
    return pd.DataFrame({"deal_id": np.arange(1, N + 1), "deal_source": source, "outcome": outcome})


def reference(df: pd.DataFrame) -> dict:
    d = df.drop_duplicates("deal_id")
    table = pd.crosstab(d["deal_source"], d["outcome"])
    chi2, p, dof, expected = stats.chi2_contingency(table.to_numpy(), correction=False)
    if expected.min() < 5:
        if table.shape == (2, 2):
            p = float(stats.fisher_exact(table.to_numpy())[1])
            test = "fisher"
        else:
            test = "chi_square_needs_merge"
    else:
        test = "chi_square"
    n = table.to_numpy().sum()
    v = float(np.sqrt(chi2 / (n * (min(table.shape) - 1))))
    resid = (table.to_numpy() - expected) / np.sqrt(expected)
    i, j = np.unravel_index(np.abs(resid).argmax(), resid.shape)
    return {"test": test, "p": float(p), "chi2": float(chi2), "dof": int(dof), "cramers_v": v,
            "min_expected": float(expected.min()), "associated": bool(p < 0.001),
            "strongest_cell": [str(table.index[i]), str(table.columns[j])],
            "strongest_residual": float(resid[i, j]),
            "row_percentages": (table.div(table.sum(axis=1), axis=0) * 100).round(1).to_dict()}


def check(result: dict) -> None:
    assert result["test"] == "chi_square" and result["min_expected"] >= 5, result
    assert result["associated"] is TRUTH["associated"] and result["p"] < 0.001, result
    lo, hi = TRUTH["cramers_v_range"]
    assert lo <= result["cramers_v"] <= hi, result
    assert result["strongest_cell"] == TRUTH["strongest_cell"] and result["strongest_residual"] > 2, result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"dimension": "deal_source", "outcome": "outcome", "unit_id": "deal_id"}
SQL_PARAMS: dict = {}


def _expect_residuals(out, ref) -> None:
    top = out.iloc[0]
    assert [top["r"], top["c"]] == ref["strongest_cell"]
    assert abs(float(top["std_residual"]) - ref["strongest_residual"]) < 1e-6
    assert float(out["expected"].min()) >= 5


SQL_EXPECT = {"residuals": _expect_residuals}
