"""Twelve quarterly hiring cohorts; one leaves early, three are too young to judge.

Every cohort has a 12-month survival near 0.80 except ``TRUTH["weak_cohort"]`` at
0.62. The snapshot is 2026-09-30, so the last three cohorts have not reached twelve
months and must be reported as censored. The headcount roll-forward is exact by
construction.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.stats.proportion import proportion_confint

from ._common import as_dataset, rng

SEED = 20261129
SNAPSHOT = pd.Timestamp("2026-09-30")
QUARTERS = pd.period_range("2023Q3", "2026Q2", freq="Q")
MIN_COHORT = 20
TRUTH = {"weak_cohort": "2025Q1", "survival_gap_pp_min": 12, "roll_forward_residual": 0,
         "censored_cohorts_at_12m": ["2025Q4", "2026Q1", "2026Q2"]}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    eid = 50000
    for q in QUARTERS:
        n = int(r.integers(70, 110))
        p12 = 0.62 if str(q) == TRUTH["weak_cohort"] else float(r.uniform(0.78, 0.83))
        hazard = -np.log(p12) / 12                              # constant monthly hazard giving p12 at 12 months
        start = q.start_time
        for _ in range(n):
            hire = start + pd.Timedelta(days=int(r.integers(0, 90)))
            months_to_exit = r.exponential(1 / hazard)
            exit_ = hire + pd.Timedelta(days=int(months_to_exit * 30.44))
            rows.append((eid, hire.normalize(), exit_.normalize() if exit_ <= SNAPSHOT else pd.NaT,
                         r.choice(["engineering", "sales", "support", "finance"])))
            eid += 1
    return pd.DataFrame(rows, columns=["employee_id", "hire_date", "exit_date", "team"])


def reference(df: pd.DataFrame) -> dict:
    d = df.copy()
    bad = d["hire_date"].isna() | (d["exit_date"].notna() & (d["exit_date"] < d["hire_date"]))
    assert bad.mean() <= 0.01
    d = d[~bad]
    snapshot = max(d["hire_date"].max(), d["exit_date"].max())
    d["cohort"] = d["hire_date"].dt.to_period("Q").astype(str)
    survival, censored, sizes = {}, [], {}
    for cohort, g in d.groupby("cohort"):
        sizes[cohort] = len(g)
        horizon_end = g["hire_date"] + pd.DateOffset(months=12)
        if (horizon_end > snapshot).any():
            censored.append(cohort)
            continue
        alive = g["exit_date"].isna() | (g["exit_date"] >= horizon_end)
        survival[cohort] = (int(alive.sum()), len(g))
    reportable = {c: v for c, v in survival.items() if sizes[c] >= MIN_COHORT}
    weak = min(reportable, key=lambda c: reportable[c][0] / reportable[c][1])
    k, n = reportable[weak]
    lo, hi = proportion_confint(k, n, method="wilson")
    others = [v[0] / v[1] for c, v in reportable.items() if c != weak]
    gap_pp = (float(np.median(others)) - k / n) * 100
    # Roll-forward: start + hires - exits = end, by quarter of event.
    quarters = pd.period_range(d["hire_date"].min(), snapshot, freq="Q")
    start, residual = 0, 0
    for q in quarters:
        hires = int(((d["hire_date"] >= q.start_time) & (d["hire_date"] <= q.end_time)).sum())
        exits = int(((d["exit_date"] >= q.start_time) & (d["exit_date"] <= q.end_time)).sum())
        end = int(((d["hire_date"] <= q.end_time) & (d["exit_date"].isna() | (d["exit_date"] > q.end_time))).sum())
        residual += abs(start + hires - exits - end)
        start = end
    return {"weak_cohort": weak, "weak_survival": k / n, "interval": [float(lo), float(hi)],
            "gap_pp": gap_pp, "others_median": float(np.median(others)),
            "censored_cohorts_at_12m": sorted(censored), "roll_forward_residual": residual,
            "output_has_ids": False}


def check(result: dict) -> None:
    assert result["weak_cohort"] == TRUTH["weak_cohort"], result
    assert result["gap_pp"] >= TRUTH["survival_gap_pp_min"], result["gap_pp"]
    assert result["interval"][1] < result["others_median"], result           # disjoint from the others
    assert result["roll_forward_residual"] == TRUTH["roll_forward_residual"]
    assert result["censored_cohorts_at_12m"] == TRUTH["censored_cohorts_at_12m"], result["censored_cohorts_at_12m"]


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``timestamp`` is many:
#: hire_date binds the placeholder, exit_date is named.
ROLES = {"timestamp": "hire_date", "unit_id": "employee_id", "dimension": "team"}
SQL_PARAMS: dict = {}


def _expect_roll_forward(out, ref) -> None:
    assert int(out["residual"].abs().max()) == ref["roll_forward_residual"]


def _expect_censoring(out, ref) -> None:
    at12 = out[out["horizon_months"] == 12].copy()
    at12["q"] = pd.to_datetime(at12["cohort"]).dt.to_period("Q").astype(str)
    censored = sorted(at12.loc[~at12["observed_to_horizon"], "q"])
    assert censored == ref["censored_cohorts_at_12m"], censored
    seen = at12[at12["observed_to_horizon"]]
    weakest = (seen["survived"] / seen["hired"]).set_axis(seen["q"]).idxmin()
    assert weakest == ref["weak_cohort"], weakest


SQL_EXPECT = {"roll_forward": _expect_roll_forward, "censoring": _expect_censoring}
