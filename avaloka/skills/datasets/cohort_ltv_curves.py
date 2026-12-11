"""Nineteen monthly cohorts of customers with geometric retention and one planted drop.

A customer in cohort c is active at age a with probability ``0.72 ** a``; the
September 2024 cohort has its age-2 retention cut by 25 points. One cohort of
twenty customers is planted so the small-cohort suppression has something to
suppress. Ages past the data end are not observed and must stay blank.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
DATA_END = pd.Timestamp("2025-12-31")
COHORTS = list(pd.date_range("2024-01-01", periods=18, freq="MS")) + [pd.Timestamp("2025-07-01")]
COHORT_SIZE = {c: (20 if c == pd.Timestamp("2025-07-01") else 80) for c in COHORTS}
DECAY = 0.72
MIN_COHORT_N = 50
TRUTH = {"dropped_cohort": "2024-09", "drop_age": 2, "min_gap_pp": 15, "suppressed_cohorts": 1}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows, cid = [], 1
    for cohort in COHORTS:
        for _ in range(COHORT_SIZE[cohort]):
            month, age = cohort, 0
            while month <= DATA_END:
                p = DECAY ** age
                if cohort.strftime("%Y-%m") == TRUTH["dropped_cohort"] and age == TRUTH["drop_age"]:
                    p -= 0.25
                if age == 0 or r.random() < p:
                    rows.append((cid, month + pd.Timedelta(days=int(r.integers(0, 28))), round(float(r.gamma(2, 20)), 2)))
                month, age = month + pd.DateOffset(months=1), age + 1
            cid += 1
    return pd.DataFrame(rows, columns=["customer_id", "activity_date", "amount"])


def reference(df: pd.DataFrame, data_end: pd.Timestamp = DATA_END, min_n: int = MIN_COHORT_N) -> dict:
    d = df.copy()
    d["period"] = d["activity_date"].dt.to_period("M")
    d = d.join(d.groupby("customer_id")["period"].min().rename("cohort"), on="customer_id")
    d["age"] = (d["period"] - d["cohort"]).apply(lambda x: x.n)
    active = d.groupby(["cohort", "age"])["customer_id"].nunique().unstack("age")
    size = active[0]
    last_full = data_end.to_period("M")
    retention = active.div(size, axis=0)
    for cohort in retention.index:                       # right-censored cells stay NaN, never 0
        max_age = (last_full - cohort).n
        observed = retention.columns <= max_age
        retention.loc[cohort, observed] = retention.loc[cohort, observed].fillna(0.0)
    assert len(retention) >= 3, "min_cohorts"
    compared = retention[size >= min_n]
    suppressed = int((size < min_n).sum())
    age = TRUTH["drop_age"]
    col = compared[age].dropna()
    worst = col.idxmin()
    others = col.drop(worst)
    return {"cohorts": len(retention), "suppressed_cohorts": suppressed, "dropped_cohort": str(worst),
            "drop_age": age, "worst_retention": round(float(col[worst]), 3),
            "median_other": round(float(others.median()), 3),
            "gap_pp": round(float((others.median() - col[worst]) * 100), 1),
            "censored_cells_blank": bool(retention.isna().any().any())}


def check(result: dict) -> None:
    assert result["dropped_cohort"] == TRUTH["dropped_cohort"], result
    assert result["gap_pp"] >= TRUTH["min_gap_pp"], result
    assert result["suppressed_cohorts"] == TRUTH["suppressed_cohorts"] and result["cohorts"] >= 3, result
    assert result["censored_cells_blank"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "customer_id", "timestamp": "activity_date", "measure": "amount"}
SQL_PARAMS = {"age": TRUTH["drop_age"]}


def _expect_curve_compare(out, ref) -> None:
    worst = out.iloc[0]
    assert worst["cohort"].strftime("%Y-%m") == ref["dropped_cohort"], worst.to_dict()
    assert abs(worst["retention"] - ref["worst_retention"]) < 0.02
    assert (out["n"] >= 50).all()


SQL_EXPECT = {"curve_compare": _expect_curve_compare}
