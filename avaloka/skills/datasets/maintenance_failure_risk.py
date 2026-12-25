"""Weekly snapshots of 400 machines; failure within 30 days driven by vibration and age.

Each machine has ten weekly snapshots; the label is "fails in the next 30 days".
A ``repair_cost`` column is filled only after a failure, so the leakage check has
a real leak to find. The Kaplan-Meier truth is the planted 30-day survival of the
fleet from its first snapshot, with machines running at the end censored.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.dummy import DummyClassifier
from sklearn.ensemble import RandomForestClassifier
from sklearn.metrics import roc_auc_score

from avaloka.stats import detect_target_leakage

from ._common import as_dataset, rng

SEED = 20261129
N_MACHINES, N_SNAPSHOTS = 400, 10
#: 30-day fleet survival is E[exp(-30·h)] over the planted hazard field (numerical integral: 0.812).
TRUTH = {"baseline_auc": 0.5, "min_model_auc": 0.75, "km_survival_30d": 0.81, "km_tolerance": 0.05}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    start = pd.Timestamp("2026-03-02")
    rows = []
    for m in range(1, N_MACHINES + 1):
        age0 = r.uniform(100, 3000)
        vib0 = r.uniform(1.0, 4.0)
        # hazard rises with vibration and age; failure day drawn once per machine
        hazard = 0.004 * np.exp(1.0 * (vib0 - 2.5) + 0.001 * (age0 - 1500))
        fail_day = r.exponential(1 / hazard)
        failed_day = int(fail_day) if fail_day < N_SNAPSHOTS * 7 + 30 else None
        for s in range(N_SNAPSHOTS):
            day = s * 7
            if failed_day is not None and day > failed_day:
                break
            vib = vib0 + 0.05 * s + r.normal(0, 0.3)
            label = int(failed_day is not None and day < failed_day <= day + 30)
            repair_cost = round(r.uniform(500, 5000), 2) if label else np.nan
            rows.append((m, start + pd.Timedelta(days=day), round(age0 + day, 0), round(vib, 3),
                         round(60 + 4 * vib + r.normal(0, 3), 1), label, repair_cost,
                         failed_day if failed_day is not None else -1))
    df = pd.DataFrame(rows, columns=["machine_id", "snapshot_date", "age_days", "vibration", "temperature",
                                     "failure_30d", "repair_cost", "_failed_day"])
    # the failure timestamp a maintenance log carries (NaT while the machine runs); derived, no draw
    first = df.groupby("machine_id")["snapshot_date"].transform("min")
    df["failure_date"] = (first + pd.to_timedelta(df["_failed_day"], unit="D")).where(df["_failed_day"] >= 0)
    return df


def _kaplan_meier(durations: np.ndarray, observed: np.ndarray, at: float) -> float:
    s = 1.0
    for t in np.sort(np.unique(durations[observed == 1])):
        if t > at:
            break
        at_risk = (durations >= t).sum()
        d = ((durations == t) & (observed == 1)).sum()
        s *= 1 - d / at_risk
    return float(s)


def reference(df: pd.DataFrame, top_k: int = 20) -> dict:
    features = ["age_days", "vibration", "temperature", "repair_cost"]
    # a column filled in only after the event leaks through its missingness, so the
    # audit also tests each column's presence indicator
    audit = df[features + ["failure_30d"]].copy()
    for f in features:
        audit[f + "__present"] = audit[f].notna().map({True: "present", False: "absent"})
    columns = [{"name": c, "unique_pct": audit[c].nunique(dropna=True) / len(audit)} for c in audit.columns]
    findings = detect_target_leakage(audit, "failure_30d", columns)
    leaked = {f["column"].replace("__present", "") for f in findings}
    clean = [f for f in features if f not in leaked]
    cutoff = df["snapshot_date"].sort_values().unique()[-3]        # last three snapshot dates are the test window
    train, test = df[df["snapshot_date"] < cutoff], df[df["snapshot_date"] >= cutoff]
    base = DummyClassifier(strategy="prior").fit(train[clean], train["failure_30d"])
    model = RandomForestClassifier(n_estimators=200, max_depth=5, min_samples_leaf=10, random_state=0,
                                   n_jobs=1).fit(train[clean], train["failure_30d"])
    p_base, p_model = base.predict_proba(test[clean])[:, 1], model.predict_proba(test[clean])[:, 1]
    y = test["failure_30d"].to_numpy()
    top = np.argsort(-p_model)[:top_k]
    # survival from first snapshot: failure day if observed, else end of window (censored)
    first = df.groupby("machine_id").agg(failed=("_failed_day", "first"))
    horizon = N_SNAPSHOTS * 7 + 30
    observed = (first["failed"] >= 0).to_numpy().astype(int)
    durations = np.where(observed == 1, first["failed"].to_numpy(), horizon).astype(float)
    return {"leaked_columns": sorted(leaked), "features_used": clean, "train_rows": len(train), "test_rows": len(test),
            "baseline_auc": float(roc_auc_score(y, p_base)), "model_auc": float(roc_auc_score(y, p_model)),
            "precision_at_k": float(y[top].mean()), "prior": float(y.mean()),
            "km_survival_30d": _kaplan_meier(durations, observed, 30.0), "censored": int((observed == 0).sum())}


def check(result: dict) -> None:
    assert "repair_cost" in result["leaked_columns"], result["leaked_columns"]
    assert "repair_cost" not in result["features_used"], result
    assert abs(result["baseline_auc"] - TRUTH["baseline_auc"]) < 1e-9, result
    assert result["model_auc"] >= TRUTH["min_model_auc"], result
    assert result["precision_at_k"] > result["prior"], result
    assert abs(result["km_survival_30d"] - TRUTH["km_survival_30d"]) <= TRUTH["km_tolerance"], result
    assert result["censored"] > 0, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "machine_id", "outcome": "failure_30d", "timestamp": "snapshot_date", "measure": "vibration"}
SQL_PARAMS = {"horizon_days": N_SNAPSHOTS * 7 + 30}


def _expect_survival(out, ref) -> None:
    assert (out["survival"].diff().dropna() <= 1e-12).all(), "a survival curve never rises"
    assert abs(float(out["survival"].iloc[-1]) - ref["km_survival_30d"]) <= TRUTH["km_tolerance"]


SQL_EXPECT = {"survival": _expect_survival}
