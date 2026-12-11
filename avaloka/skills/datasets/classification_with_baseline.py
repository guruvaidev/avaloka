"""A 70/30 binary target driven by three of five features.

The latent score is thresholded at its 70th percentile, so the majority share is
exactly ``TRUTH["majority_share"]`` and the majority-class baseline's accuracy is
known before any model is trained. Two noise features are planted so the model
has something to ignore.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split

from ._common import as_dataset, rng

SEED = 20261129
N = 3000
TRUTH = {"majority_share": 0.7, "min_macro_f1_gain": 0.2, "min_auc": 0.8}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    x = r.normal(size=(N, 5))
    latent = 1.5 * x[:, 0] - 1.2 * x[:, 1] + 1.0 * x[:, 2] + r.normal(scale=1.2, size=N)
    y = (latent > np.quantile(latent, TRUTH["majority_share"])).astype(int)
    df = pd.DataFrame(x, columns=["tenure_z", "usage_z", "support_z", "noise_a", "noise_b"]).round(4)
    df["converted"] = y
    return df


def reference(df: pd.DataFrame) -> dict:
    """Baseline first, stratified holdout, every metric on the holdout only."""
    X, y = df.drop(columns=["converted"]), df["converted"]
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.25, stratify=y, random_state=SEED)
    base = DummyClassifier(strategy="most_frequent").fit(X_tr, y_tr)
    model = HistGradientBoostingClassifier(max_iter=100, random_state=SEED).fit(X_tr, y_tr)
    bp, mp = base.predict(X_te), model.predict(X_te)
    return {
        "baseline_accuracy": float(accuracy_score(y_te, bp)),
        "baseline_macro_f1": float(f1_score(y_te, bp, average="macro")),
        "model_accuracy": float(accuracy_score(y_te, mp)),
        "model_macro_f1": float(f1_score(y_te, mp, average="macro")),
        "model_auc": float(roc_auc_score(y_te, model.predict_proba(X_te)[:, 1])),
        "n_holdout": int(len(y_te)), "seed": SEED,
    }


def check(result: dict) -> None:
    assert abs(result["baseline_accuracy"] - TRUTH["majority_share"]) <= 0.02, result
    assert result["model_macro_f1"] - result["baseline_macro_f1"] >= TRUTH["min_macro_f1_gain"], result
    assert result["model_auc"] >= TRUTH["min_auc"], result
    assert result["model_accuracy"] > result["baseline_accuracy"], result


dataset = as_dataset(generate, TRUTH)
