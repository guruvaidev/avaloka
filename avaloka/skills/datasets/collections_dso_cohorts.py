"""Invoices from two onboarding cohorts over three quarters; one cohort slips.

Customers onboarded in Q1 2026 take 30 days to pay in Q1, 34.5 in Q2 and 39 in Q3
(a 9-day drift); the Q2 cohort pays in 32 days in both its quarters. Some Q3
invoices are still open at the as-of date and carry no payment date.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"q1_cohort_drift_days": 9.0, "q2_cohort_drift_days": 0.0, "open_invoices_excluded": True}
AS_OF = pd.Timestamp("2026-10-15")
#: cohort -> {invoice quarter: typical days to pay}
PAY_DAYS = {"2026Q1": {"2026Q1": 30.0, "2026Q2": 34.5, "2026Q3": 39.0}, "2026Q2": {"2026Q2": 32.0, "2026Q3": 32.0}}
QUARTER_START = {"2026Q1": "2026-01-01", "2026Q2": "2026-04-01", "2026Q3": "2026-07-01"}
INVOICES_PER_CELL = 160


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    customers = {"2026Q1": [f"C1{i:03d}" for i in range(60)], "2026Q2": [f"C2{i:03d}" for i in range(60)]}
    for cohort, quarters in PAY_DAYS.items():
        onboarded = pd.Timestamp(QUARTER_START[cohort])
        for q, days in quarters.items():
            start = pd.Timestamp(QUARTER_START[q])
            issue = start + pd.to_timedelta(r.integers(0, 90, INVOICES_PER_CELL), unit="D")
            # symmetric noise around the planted centre keeps median and mean together
            dtp = np.clip(np.round(days + r.normal(0, 3, INVOICES_PER_CELL)), 5, None)
            for cust, d, n in zip(np.array(customers[cohort])[r.integers(0, 60, INVOICES_PER_CELL)], issue, dtp):
                paid = d + pd.Timedelta(days=int(n))
                rows.append((cust, onboarded, d, paid if paid <= AS_OF else pd.NaT, round(float(r.uniform(500, 5_000)), 2)))
    df = pd.DataFrame(rows, columns=["customer_id", "onboarded_at", "invoice_date", "paid_date", "amount"])
    df = df.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    df.insert(0, "invoice_id", [f"INV{i:05d}" for i in range(1, len(df) + 1)])
    return df


def reference(df: pd.DataFrame, as_of: pd.Timestamp = AS_OF) -> dict:
    d = df.assign(cohort=df["onboarded_at"].dt.to_period("Q").astype(str),
                  quarter=df["invoice_date"].dt.to_period("Q").astype(str))
    open_mask = d["paid_date"].isna()
    paid = d[~open_mask].assign(days=lambda x: (x["paid_date"] - x["invoice_date"]).dt.days)
    cell = paid.groupby(["cohort", "quarter"])["days"].agg(median="median", mean="mean", n="size")
    cell["paid_in_30"] = paid.assign(p30=lambda x: x["days"] <= 30).groupby(["cohort", "quarter"])["p30"].mean()
    drift = {}
    for cohort, g in cell.groupby(level=0):
        g = g[g["n"] >= 30]
        if len(g) >= 2:
            first, last = g.iloc[0], g.iloc[-1]
            same_direction = np.sign(last["median"] - first["median"]) == np.sign(last["mean"] - first["mean"])
            drift[cohort] = {"median_drift": float(last["median"] - first["median"]),
                             "mean_drift": float(last["mean"] - first["mean"]), "agree": bool(same_direction)}
    dso = {}
    for q in sorted(d["quarter"].unique()):
        q_end = pd.Period(q).end_time.normalize()
        issued = d[d["quarter"] == q]
        receivable = d[(d["invoice_date"] <= q_end) & (d["paid_date"].isna() | (d["paid_date"] > q_end))]["amount"].sum()
        dso[q] = float(receivable / issued["amount"].sum() * ((q_end - pd.Period(q).start_time).days + 1))
    return {"drift": drift, "dso": dso, "open_invoices": int(open_mask.sum()),
            "open_share_latest": float(open_mask[d["quarter"] == max(dso)].mean()),
            "cells": {f"{c}/{q}": {"median": float(v["median"]), "n": int(v["n"])} for (c, q), v in cell.iterrows()}}


def check(result: dict) -> None:
    q1, q2 = result["drift"]["2026Q1"], result["drift"]["2026Q2"]
    assert abs(q1["median_drift"] - TRUTH["q1_cohort_drift_days"]) <= 1.5 and q1["agree"], result
    assert abs(q2["median_drift"] - TRUTH["q2_cohort_drift_days"]) < 2, result
    assert result["open_invoices"] > 0 and TRUTH["open_invoices_excluded"], result
    assert all(v["n"] >= 30 for v in result["cells"].values()), result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun). ``timestamp`` is many:
#: invoice_date binds the placeholder; paid_date and onboarded_at are named in the queries.
ROLES = {"unit_id": "customer_id", "timestamp": "invoice_date", "measure": "amount"}
SQL_PARAMS: dict = {}


def _expect_drift(out, ref) -> None:
    d = {str(pd.Timestamp(c).to_period("Q")): float(v) for c, v in zip(out["cohort"], out["drift_days"])}
    for cohort, r in ref["drift"].items():
        assert abs(d[cohort] - r["median_drift"]) <= 1.5, (cohort, d[cohort], r)


def _expect_days_to_pay(out, ref) -> None:
    assert out["paid_invoices"].min() >= 30 and (out["paid_in_30_rate"].between(0, 1)).all()


SQL_EXPECT = {"drift": _expect_drift, "days_to_pay": _expect_days_to_pay}
