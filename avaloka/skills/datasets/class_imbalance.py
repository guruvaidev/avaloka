"""Two percent positives, well separated on two of four features.

The always-negative classifier scores ``TRUTH["baseline_accuracy"]`` and a macro-F1
near 0.49; a weighted model with the threshold chosen on a validation split must
reach ``TRUTH["min_tuned_macro_f1"]`` on the test split. Prevalence and baseline
accuracy are exact because the splits are stratified.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import accuracy_score, average_precision_score, confusion_matrix, f1_score, roc_auc_score
from sklearn.model_selection import train_test_split

from ._common import as_dataset, rng

SEED = 20261129
N, N_POS = 4000, 80
TRUTH = {"prevalence": 0.02, "baseline_accuracy": 0.98, "baseline_macro_f1": 0.49, "min_tuned_macro_f1": 0.65}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    x = r.normal(size=(N, 4))
    y = np.zeros(N, dtype=int)
    pos = r.choice(N, N_POS, replace=False)
    y[pos] = 1
    x[pos, 0] += 2.5
    x[pos, 1] -= 2.5
    df = pd.DataFrame(x, columns=["amount_z", "velocity_z", "hour_z", "distance_z"]).round(4)
    df["flagged"] = y
    return df


def reference(df: pd.DataFrame) -> dict:
    X, y = df.drop(columns=["flagged"]), df["flagged"]
    X_tr, X_rest, y_tr, y_rest = train_test_split(X, y, test_size=0.5, stratify=y, random_state=SEED)
    X_val, X_te, y_val, y_te = train_test_split(X_rest, y_rest, test_size=0.5, stratify=y_rest, random_state=SEED)
    always_neg = np.zeros(len(y_te), dtype=int)
    model = HistGradientBoostingClassifier(max_iter=100, class_weight="balanced", random_state=SEED).fit(X_tr, y_tr)
    p_val, p_te = model.predict_proba(X_val)[:, 1], model.predict_proba(X_te)[:, 1]
    grid = np.linspace(0.05, 0.95, 19)
    threshold = float(grid[np.argmax([f1_score(y_val, p_val >= t, average="macro") for t in grid])])
    pred = (p_te >= threshold).astype(int)
    return {
        "prevalence": float(y_te.mean()),
        "baseline_accuracy": float(accuracy_score(y_te, always_neg)),
        "baseline_macro_f1": float(f1_score(y_te, always_neg, average="macro")),
        "tuned_threshold": threshold,
        "tuned_macro_f1": float(f1_score(y_te, pred, average="macro")),
        "tuned_accuracy": float(accuracy_score(y_te, pred)),
        "pr_auc": float(average_precision_score(y_te, p_te)),
        "roc_auc": float(roc_auc_score(y_te, p_te)),
        "confusion": confusion_matrix(y_te, pred).tolist(),
    }


def check(result: dict) -> None:
    assert abs(result["prevalence"] - TRUTH["prevalence"]) < 0.005, result
    assert abs(result["baseline_accuracy"] - TRUTH["baseline_accuracy"]) < 0.005, result
    assert abs(result["baseline_macro_f1"] - TRUTH["baseline_macro_f1"]) < 0.01, result
    assert result["tuned_macro_f1"] >= TRUTH["min_tuned_macro_f1"], result
    assert result["pr_auc"] > TRUTH["prevalence"], result


dataset = as_dataset(generate, TRUTH)
