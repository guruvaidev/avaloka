"""Employees with attrition driven by short tenure and a manager change.

Log-odds of leaving rise by ``TRUTH["short_tenure_log_odds"]`` under one year of
tenure and by ``TRUTH["manager_change_log_odds"]`` after a manager change; pay
ratio is a weak negative. Three tenure-band × team cells are planted under five
employees so the suppression guard has work to do.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ._common import as_dataset, rng

SEED = 20261129
K = 5
TEAMS = ["engineering", "sales", "support", "finance", "legal"]
BANDS = ["<1y", "1-3y", "3-5y", "5y+"]
TRUTH = {"short_tenure_log_odds": 0.9, "manager_change_log_odds": 0.7, "suppressed_cells": 3}


def _tenure(r, band: str, size: int) -> np.ndarray:
    lo, hi = {"<1y": (1, 11.9), "1-3y": (12, 35.9), "3-5y": (36, 59.9), "5y+": (60, 180)}[band]
    return r.uniform(lo, hi, size)


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    # Cell sizes are fixed so exactly three tenure-band × team cells fall under K:
    # legal/<1y (2), legal/3-5y (4) and finance/<1y (4).
    plan = {"engineering": [90, 240, 170, 110], "sales": [50, 150, 100, 60], "support": [40, 120, 80, 50],
            "finance": [4, 100, 40, 36], "legal": [2, 14, 4, 10]}
    teams, bands, tenure = [], [], []
    for team, sizes in plan.items():
        for band, size in zip(BANDS, sizes):
            teams += [team] * size
            bands += [band] * size
            tenure.append(_tenure(r, band, size))
    tenure = np.concatenate(tenure)
    n = len(teams)
    manager_changed = r.random(n) < 0.3
    pay_ratio = np.clip(r.normal(1.0, 0.1, n), 0.7, 1.4)
    short = tenure < 12
    logit = -1.6 + TRUTH["short_tenure_log_odds"] * short + TRUTH["manager_change_log_odds"] * manager_changed \
        - 0.8 * (pay_ratio - 1.0)
    left = r.random(n) < 1 / (1 + np.exp(-logit))
    df = pd.DataFrame({
        "employee_id": np.arange(100000, 100000 + n),
        "team": teams, "tenure_months": np.round(tenure, 1), "tenure_band": bands,
        "manager_changed": manager_changed.astype(int), "pay_ratio": np.round(pay_ratio, 3),
        "attrited": left.astype(int),
    })
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def _suppress(table: pd.DataFrame, counts: pd.DataFrame) -> tuple[pd.DataFrame, int]:
    """Blank cells under K employees. No marginal totals are published beside the
    table, so a single suppressed cell cannot be recovered by subtraction."""
    mask = counts["n"] < K
    return table.mask(mask), int(mask.to_numpy().sum())


def reference(df: pd.DataFrame) -> dict:
    d = df.drop(columns=["employee_id"])                           # no identifier past this line
    counts = d.groupby(["tenure_band", "team"]).agg(n=("attrited", "size"), leavers=("attrited", "sum")).unstack("team")
    counts = counts.fillna(0).astype(int)
    rate = counts["leavers"] / counts["n"].where(counts["n"] > 0)
    rate_table, suppressed = _suppress(rate, counts)
    X = pd.DataFrame({"short_tenure": (d["tenure_band"] == "<1y").astype(int),
                      "manager_changed": d["manager_changed"], "pay_ratio_centred": d["pay_ratio"] - 1.0})
    events = int(d["attrited"].sum())
    assert events >= 10 * X.shape[1], "fewer than 10 leavers per predictor"
    for c in ("short_tenure", "manager_changed"):                # separation check
        assert 0 < d.loc[X[c] == 1, "attrited"].mean() < 1
    fit = sm.Logit(d["attrited"], sm.add_constant(X)).fit(disp=0, cov_type="HC1")
    ci = np.exp(fit.conf_int())
    ors = {k: {"odds_ratio": float(np.exp(fit.params[k])), "interval": [float(ci.loc[k, 0]), float(ci.loc[k, 1])],
               "leavers": int(d.loc[X[k] == 1, "attrited"].sum()) if k != "pay_ratio_centred" else events}
           for k in X.columns}
    return {"odds_ratios": ors, "suppressed_cells": suppressed, "events": events,
            "rate_table_has_ids": any("id" in str(c).lower() for c in rate_table.columns)}


def check(result: dict) -> None:
    ors = result["odds_ratios"]
    for key, truth in (("short_tenure", TRUTH["short_tenure_log_odds"]), ("manager_changed", TRUTH["manager_change_log_odds"])):
        lo, hi = ors[key]["interval"]
        assert lo <= float(np.exp(truth)) <= hi and lo > 1.0, (key, ors[key])
    assert result["suppressed_cells"] == TRUTH["suppressed_cells"], result["suppressed_cells"]
    assert result["rate_table_has_ids"] is False


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``dimension`` is many:
#: tenure_band binds the placeholder, team is named.
ROLES = {"outcome": "attrited", "measure": "pay_ratio", "dimension": "tenure_band", "unit_id": "employee_id"}
SQL_PARAMS: dict = {}


def _expect_rate_table(out, ref) -> None:
    assert int(out["headcount"].isna().sum()) == TRUTH["suppressed_cells"], int(out["headcount"].isna().sum())
    assert not {"employee_id", "name", "email"} & set(out.columns)


def _expect_events(out, ref) -> None:
    row = out.iloc[0]
    assert int(row["leavers_short_tenure"]) == ref["odds_ratios"]["short_tenure"]["leavers"]
    assert int(row["leavers_manager_changed"]) == ref["odds_ratios"]["manager_changed"]["leavers"]
    assert bool(row["enough_events_per_term"])


SQL_EXPECT = {"rate_table": _expect_rate_table, "events_per_predictor": _expect_events}
