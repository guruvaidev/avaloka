"""Eight scoring features in a reference month and a current month; two drift.

``f2`` shifts by one standard deviation and ``f5`` doubles its spread; the other six
are drawn from the same distribution in both months. PSI with bins fixed on the
reference deciles must flag exactly those two.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
FEATURES = [f"f{i}" for i in range(1, 9)]
TRUTH = {"drifted": ["f2", "f5"], "psi_threshold": 0.2}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    ref = pd.DataFrame(r.normal(size=(N, 8)), columns=FEATURES)
    cur = pd.DataFrame(r.normal(size=(N, 8)), columns=FEATURES)
    cur["f2"] += 1.0
    cur["f5"] *= 2.0
    ref["period"], cur["period"] = "reference", "current"
    return pd.concat([ref, cur]).round(4).reset_index(drop=True)


def psi(ref: np.ndarray, cur: np.ndarray, bins: int = 10) -> float:
    edges = np.percentile(ref, np.linspace(0, 100, bins + 1))
    edges[0], edges[-1] = -np.inf, np.inf
    p = np.histogram(ref, edges)[0] / len(ref)
    q = np.histogram(cur, edges)[0] / len(cur)
    p, q = np.clip(p, 1e-4, None), np.clip(q, 1e-4, None)
    return float(np.sum((q - p) * np.log(q / p)))


def reference(df: pd.DataFrame) -> dict:
    ref, cur = df[df["period"] == "reference"], df[df["period"] == "current"]
    table = {}
    for f in FEATURES:
        a, b = ref[f].to_numpy(), cur[f].to_numpy()
        ks = stats.ks_2samp(a, b)
        v = psi(a, b)
        table[f] = {"psi": v, "ks_p": float(ks.pvalue),
                    "drifted": v > TRUTH["psi_threshold"] or (ks.pvalue < 0.01 and v > 0.1)}
    return {"drifted": [f for f in FEATURES if table[f]["drifted"]], "table": table,
            "n_reference": int(len(ref)), "n_current": int(len(cur))}


def check(result: dict) -> None:
    assert result["drifted"] == TRUTH["drifted"], result["table"]
    assert all(result["table"][f]["psi"] < 0.1 for f in FEATURES if f not in TRUTH["drifted"]), result["table"]


dataset = as_dataset(generate, TRUTH)

#: role -> column; ``measure`` is one feature (f2, a planted shift), ``dimension`` the period label.
ROLES = {"measure": "f2", "dimension": "period"}
SQL_PARAMS: dict = {}


def _expect_psi(out, ref) -> None:
    psi_sql = float(out["psi"].iloc[0])
    assert abs(psi_sql - ref["table"]["f2"]["psi"]) < 0.05 and psi_sql > TRUTH["psi_threshold"]


SQL_EXPECT = {"psi": _expect_psi}
