"""A 12% readmission outcome driven by four clinical fields, with one tiny ward.

The latent risk is thresholded at its 88th percentile so prevalence is exact; the
``ward`` column has one group of seven patients that a report must suppress (n < 11).
Baseline AUC is 0.5 by construction (the prior), and the model must beat it with a
Brier score under the planted bound.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.metrics import brier_score_loss, roc_auc_score
from sklearn.model_selection import train_test_split

from ._common import as_dataset, rng

SEED = 20261129
N = 3000
SUPPRESS_BELOW = 11
TRUTH = {"prevalence": 0.12, "baseline_auc": 0.5, "min_model_auc": 0.75, "max_brier": 0.1, "suppressed_subgroups": 1}
FEATURES = ["age", "prior_admissions", "length_of_stay", "n_medications"]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    age = r.normal(65, 12, N).clip(18, 98).round(0)
    prior = r.poisson(1.2, N)
    los = r.gamma(2.0, 2.5, N).round(1)
    meds = r.poisson(8, N)
    latent = 0.03 * (age - 65) + 0.6 * prior + 0.12 * los + 0.08 * (meds - 8) + r.normal(scale=0.9, size=N)
    readmit = (latent > np.quantile(latent, 1 - TRUTH["prevalence"])).astype(int)
    ward = r.choice(["cardiology", "general", "orthopaedics", "respiratory"], N, p=[0.3, 0.4, 0.2, 0.1])
    ward[:7] = "transplant"                      # the small cell
    return pd.DataFrame({"patient_id": np.arange(1, N + 1), "age": age, "prior_admissions": prior,
                         "length_of_stay": los, "n_medications": meds, "ward": ward, "readmitted_30d": readmit})


def reference(df: pd.DataFrame) -> dict:
    X, y = df[FEATURES], df["readmitted_30d"]
    X_tr, X_te, y_tr, y_te = train_test_split(X, y, test_size=0.25, stratify=y, random_state=SEED)
    base = DummyClassifier(strategy="prior").fit(X_tr, y_tr)
    model = HistGradientBoostingClassifier(max_iter=100, random_state=SEED).fit(X_tr, y_tr)
    p = model.predict_proba(X_te)[:, 1]
    counts = df["ward"].value_counts()
    return {"prevalence": float(y_te.mean()),
            "baseline_auc": float(roc_auc_score(y_te, base.predict_proba(X_te)[:, 1])),
            "baseline_brier": float(brier_score_loss(y_te, base.predict_proba(X_te)[:, 1])),
            "model_auc": float(roc_auc_score(y_te, p)), "model_brier": float(brier_score_loss(y_te, p)),
            "suppressed_subgroups": int((counts < SUPPRESS_BELOW).sum()),
            "subgroup_table": {w: int(n) for w, n in counts.items() if n >= SUPPRESS_BELOW}}


def check(result: dict) -> None:
    assert abs(result["prevalence"] - TRUTH["prevalence"]) < 0.005, result
    assert abs(result["baseline_auc"] - TRUTH["baseline_auc"]) < 1e-9, result
    assert result["model_auc"] >= TRUTH["min_model_auc"] and result["model_brier"] < TRUTH["max_brier"], result
    assert result["suppressed_subgroups"] == TRUTH["suppressed_subgroups"], result
    assert "transplant" not in result["subgroup_table"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"outcome": "readmitted_30d", "measure": "age", "dimension": "ward", "unit_id": "patient_id"}
SQL_PARAMS: dict = {}


def _expect_suppression(out, ref) -> None:
    assert "transplant" not in set(out["subgroup"]) and (out["n"] >= 11).all()


SQL_EXPECT = {"suppression": _expect_suppression}
