"""A linear-in-the-logit outcome, so a regularised linear model ties the trees.

Three families are scored on identical stratified folds. Because the truth is
linear, boosting and the forest land within one fold standard deviation of the
linear model, and the parsimony rule picks ``linear``.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier, RandomForestClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.model_selection import StratifiedKFold, cross_val_score

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
SIMPLEST_FIRST = ["linear", "random_forest", "gradient_boosting"]
TRUTH = {"winner": "linear", "rule": "within_one_std_simplest"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    x = r.normal(size=(N, 4))
    logit = 0.9 * x[:, 0] - 0.7 * x[:, 1] + 0.5 * x[:, 2] + 0.2 * x[:, 3]
    y = (r.random(N) < 1 / (1 + np.exp(-logit))).astype(int)
    df = pd.DataFrame(x, columns=["tenure_z", "usage_z", "support_z", "discount_z"]).round(4)
    df["renewed"] = y
    return df


def families() -> dict:
    return {"linear": LogisticRegression(max_iter=500),
            "random_forest": RandomForestClassifier(n_estimators=60, random_state=SEED, n_jobs=1),
            "gradient_boosting": HistGradientBoostingClassifier(max_iter=100, random_state=SEED)}


def reference(df: pd.DataFrame) -> dict:
    X, y = df.drop(columns=["renewed"]), df["renewed"]
    folds = StratifiedKFold(5, shuffle=True, random_state=SEED)
    scores = {name: cross_val_score(m, X, y, cv=folds, scoring="roc_auc") for name, m in families().items()}
    table = {k: [float(v.mean()), float(v.std())] for k, v in scores.items()}
    best = max(table, key=lambda k: table[k][0])
    bar = table[best][0] - table[best][1]
    winner = next(f for f in SIMPLEST_FIRST if table[f][0] >= bar)
    return {"cv_auc": table, "best_mean": best, "winner": winner, "rule": "within_one_std_simplest",
            "same_folds": True}


def check(result: dict) -> None:
    assert result["winner"] == TRUTH["winner"] and result["rule"] == TRUTH["rule"], result["cv_auc"]
    assert all(len(v) == 2 and v[1] > 0 for v in result["cv_auc"].values()), result["cv_auc"]


dataset = as_dataset(generate, TRUTH)
