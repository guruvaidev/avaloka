"""A credit file with two leaks: a post-outcome status and a near-copy flag.

``status_after_review`` is a deterministic function of the target;
``collections_flag`` is the target with 1.5% of rows flipped (|corr| about 0.97,
under Avaloka's 0.98 correlation rule but over the single-feature AUC rule). Three
legitimate features carry ordinary signal and must not be flagged.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from avaloka.stats import detect_target_leakage

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
TRUTH = {"leaking": ["collections_flag", "status_after_review"], "clean": ["income", "tenure_months", "utilization"]}
NAME_TOKENS = re.compile(r"(after|post|outcome|status|result|final)", re.IGNORECASE)
AUC_LIMIT = 0.95


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    income = r.lognormal(10.5, 0.4, N)
    tenure = r.integers(1, 120, N)
    util = r.beta(2, 3, N)
    latent = -0.9 * (np.log(income) - 10.5) / 0.4 - 0.01 * tenure + 2.0 * util + r.normal(scale=1.0, size=N)
    default = (latent > np.quantile(latent, 0.7)).astype(int)
    flips = r.random(N) < 0.015
    collections = np.where(flips, 1 - default, default)
    return pd.DataFrame({
        "income": income.round(2), "tenure_months": tenure, "utilization": util.round(4),
        "collections_flag": collections,
        "status_after_review": np.where(default == 1, "written_off", "approved"),
        "default": default,
    })


def reference(df: pd.DataFrame, target: str = "default") -> dict:
    """Avaloka's detector, then the two rules it does not apply: single-feature AUC and name tokens."""
    features = [c for c in df.columns if c != target]
    columns = [{"name": c, "role": "measure", "unique_pct": df[c].nunique() / len(df)} for c in features]
    flagged = {f["column"]: f["kind"] for f in detect_target_leakage(df, target, columns)}
    y = df[target]
    for c in features:
        if c in flagged:
            continue
        s = df[c]
        if pd.api.types.is_numeric_dtype(s):
            auc = roc_auc_score(y, s)
            auc = max(auc, 1 - auc)
            if auc > AUC_LIMIT:
                flagged[c] = f"single_feature_auc_{auc:.3f}"
        if NAME_TOKENS.search(c):
            flagged[c] = flagged.get(c, "name_token")
    return {"leaking": sorted(flagged), "reasons": flagged,
            "clean": sorted(c for c in features if c not in flagged),
            "trained_without": sorted(flagged)}


def check(result: dict) -> None:
    assert result["leaking"] == TRUTH["leaking"], result
    assert result["clean"] == TRUTH["clean"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column; ``dimension`` is one candidate column, whose target purity per value is the leak signature.
ROLES = {"outcome": "default", "measure": "income", "dimension": "status_after_review"}
SQL_PARAMS: dict = {}


def _expect_purity(out, ref) -> None:
    # a leaking column is nearly pure in the target within each of its values
    assert (out["purity"] >= 0.95).all() and "status_after_review" in ref["leaking"]


SQL_EXPECT = {"purity_by_candidate": _expect_purity}
