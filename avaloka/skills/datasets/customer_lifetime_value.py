"""Sixteen monthly acquisition cohorts with a planted 12-month LTV.

Each customer's monthly revenue decays 10 % an age-month from a level set so
that the expected 12-month margin per acquired customer is
``TRUTH["mature_ltv_12m"]``. The last three cohorts with twelve observed
months pay 10 % more. Cohorts acquired after that have fewer than twelve
months in the data and must be reported as censored, not extrapolated.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_PER_COHORT = 60
DECAY = 0.9                  # revenue at age a is DECAY ** a of the first month's
MARGIN_RATE = 0.4
DATA_END = pd.Timestamp("2025-12-31")
COHORTS = pd.date_range("2024-01-01", periods=16, freq="MS")
TRUTH = {"mature_ltv_12m": 180.0, "uplift_cohorts": ["2024-11", "2024-12", "2025-01"], "censored_cohorts": 3}
# first-month revenue v such that MARGIN_RATE * v * sum_{a<12} DECAY^a = 180
FIRST_MONTH_REVENUE = TRUTH["mature_ltv_12m"] / MARGIN_RATE / sum(DECAY ** a for a in range(12))


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows, cid = [], 1
    for cohort in COHORTS:
        uplift = 1.10 if cohort.strftime("%Y-%m") in TRUTH["uplift_cohorts"] else 1.0
        for _ in range(N_PER_COHORT):
            month, age = cohort, 0
            while month <= DATA_END:
                rows.append((cid, month, round(FIRST_MONTH_REVENUE * DECAY ** age * uplift * float(r.normal(1.0, 0.1)), 2)))
                month, age = month + pd.DateOffset(months=1), age + 1
            cid += 1
    return pd.DataFrame(rows, columns=["customer_id", "invoice_month", "revenue"])


def reference(df: pd.DataFrame, margin_rate: float = MARGIN_RATE, data_end: pd.Timestamp = DATA_END,
              horizon: int = 12) -> dict:
    d = df.copy()
    d["invoice_month"] = d["invoice_month"].dt.to_period("M")
    first = d.groupby("customer_id")["invoice_month"].min().rename("cohort")
    d = d.join(first, on="customer_id")
    d["age"] = (d["invoice_month"] - d["cohort"]).apply(lambda x: x.n)
    d["margin"] = d["revenue"] * margin_rate
    acquired = d.groupby("cohort")["customer_id"].nunique()
    last_full = data_end.to_period("M")
    out = {}
    for cohort, g in d.groupby("cohort"):
        max_age = (last_full - cohort).n
        cum = g.groupby("age")["margin"].sum().reindex(range(max_age + 1), fill_value=0.0).cumsum() / acquired[cohort]
        censored = max_age < horizon - 1
        out[str(cohort)] = {"acquired": int(acquired[cohort]), "max_age": int(max_age), "censored": censored,
                            "ltv_12m": None if censored else round(float(cum.loc[horizon - 1]), 2),
                            "margin_to_date": round(float(cum.iloc[-1]), 2)}
    mature = {k: v["ltv_12m"] for k, v in out.items() if not v["censored"]}
    return {"cohorts": out, "mature": mature, "censored_cohorts": sum(v["censored"] for v in out.values()),
            "margin_rate": margin_rate}


def check(result: dict) -> None:
    mature = result["mature"]
    base = [v for k, v in mature.items() if k not in TRUTH["uplift_cohorts"]]
    mean_base = sum(base) / len(base)
    assert abs(mean_base - TRUTH["mature_ltv_12m"]) <= 0.05 * TRUTH["mature_ltv_12m"], (mean_base, mature)
    for k in TRUTH["uplift_cohorts"]:
        assert mature[k] > mean_base * 1.05, (k, mature[k], mean_base)
    assert result["censored_cohorts"] == TRUTH["censored_cohorts"], result["censored_cohorts"]
    assert all(v["ltv_12m"] is None for v in result["cohorts"].values() if v["censored"])


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "customer_id", "timestamp": "invoice_month", "measure": "revenue"}
SQL_PARAMS = {"margin_rate": MARGIN_RATE}


def _expect_cumulative_margin(out, ref) -> None:
    first = out[out["cohort"] == out["cohort"].min()]
    ltv12 = float(first[first["age"] == 11]["cumulative_margin_per_customer"].iloc[0])
    expected = ref["cohorts"][out["cohort"].min().strftime("%Y-%m")]["ltv_12m"]
    assert abs(ltv12 - expected) < 0.01 * expected, (ltv12, expected)


SQL_EXPECT = {"cumulative_margin": _expect_cumulative_margin}
