"""Repeated rows per customer with a memorisable per-customer effect.

Each of 300 customers contributes ten rows and a numeric id the model can learn;
the outcome depends mostly on a per-customer random effect. Random K-fold lets the
model see every customer in training, so its AUC is optimistic by at least
``TRUTH["min_optimism_gap"]`` over grouped K-fold.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.model_selection import GroupKFold, StratifiedKFold, cross_val_score

from ._common import as_dataset, rng

SEED = 20261129
N_CUSTOMERS, ROWS_EACH = 300, 10
TRUTH = {"recommended": "grouped", "min_optimism_gap": 0.05}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    effect = r.normal(0, 2.0, N_CUSTOMERS)
    cid = np.repeat(np.arange(1, N_CUSTOMERS + 1), ROWS_EACH)
    x1, x2 = r.normal(size=len(cid)), r.normal(size=len(cid))
    latent = effect[cid - 1] + 0.3 * x1 + 0.2 * x2 + r.normal(size=len(cid))
    y = (latent > 0).astype(int)
    return pd.DataFrame({"customer_id": cid, "month": np.tile(np.arange(1, ROWS_EACH + 1), N_CUSTOMERS),
                         "x1": x1.round(4), "x2": x2.round(4), "renewed": y})


def reference(df: pd.DataFrame) -> dict:
    X, y, groups = df[["customer_id", "x1", "x2"]], df["renewed"], df["customer_id"]
    model = HistGradientBoostingClassifier(max_iter=100, random_state=SEED)
    random_scores = cross_val_score(model, X, y, cv=StratifiedKFold(5, shuffle=True, random_state=SEED), scoring="roc_auc")
    grouped_scores = cross_val_score(model, X, y, cv=GroupKFold(5), groups=groups, scoring="roc_auc")
    repeats = bool(df["customer_id"].duplicated().any())
    return {"random_auc": [float(random_scores.mean()), float(random_scores.std())],
            "grouped_auc": [float(grouped_scores.mean()), float(grouped_scores.std())],
            "optimism_gap": float(random_scores.mean() - grouped_scores.mean()),
            "ids_repeat": repeats, "recommended": "grouped" if repeats else "stratified"}


def check(result: dict) -> None:
    assert result["recommended"] == TRUTH["recommended"], result
    assert result["optimism_gap"] >= TRUTH["min_optimism_gap"], result


dataset = as_dataset(generate, TRUTH)

ROLES = {"outcome": "renewed", "measure": "x1", "unit_id": "customer_id", "timestamp": "month"}
SQL_PARAMS: dict = {}


def _expect_structure(out, ref) -> None:
    row = out.iloc[0]
    assert int(row["rows"]) == len(generate()) and row["rows_per_unit"] > 1    # ids repeat: grouped folds
    assert ref["recommended"] == "grouped"


SQL_EXPECT = {"structure": _expect_structure}
