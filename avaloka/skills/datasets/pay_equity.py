"""Two groups, a 12% raw pay gap of which 3% is unexplained by level and tenure.

Group B sits lower in the level distribution; the level premium accounts for the
rest of the raw gap. The adjusted coefficient on the group indicator is planted at
``-0.03`` on log pay.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
TRUTH = {"raw_gap_pct": 12.0, "adjusted_gap_pct": 3.0, "tolerance_pp": 1.5}
LEVELS = ["L1", "L2", "L3", "L4", "L5"]
LEVEL_PREMIUM = {"L1": 0.0, "L2": 0.18, "L3": 0.36, "L4": 0.56, "L5": 0.80}
FAMILIES = ["engineering", "sales", "operations", "finance"]
LOCATIONS = ["hub", "regional", "remote"]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    group = r.choice(["A", "B"], N, p=[0.55, 0.45])
    # B is concentrated in lower levels; the mix is tuned so the raw gap is ~12%.
    level = np.where(group == "A", r.choice(LEVELS, N, p=[0.12, 0.23, 0.30, 0.23, 0.12]),
                     r.choice(LEVELS, N, p=[0.22, 0.30, 0.27, 0.15, 0.06]))
    tenure = np.round(r.gamma(2.0, 2.5, N), 1)
    family = r.choice(FAMILIES, N)
    location = r.choice(LOCATIONS, N, p=[0.5, 0.3, 0.2])
    log_pay = (np.log(60000) + np.array([LEVEL_PREMIUM[l] for l in level]) + 0.012 * tenure
               + np.where(family == "engineering", 0.10, 0.0) + np.where(location == "hub", 0.08, 0.0)
               - TRUTH["adjusted_gap_pct"] / 100 * (group == "B") + r.normal(0, 0.06, N))
    return pd.DataFrame({"employee_id": np.arange(1, N + 1), "group": group, "level": level,
                         "tenure_years": tenure, "job_family": family, "location": location,
                         "base_pay": np.round(np.exp(log_pay), 0)})


def reference(df: pd.DataFrame) -> dict:
    d = df[df["base_pay"] > 0].copy()
    d["log_pay"] = np.log(d["base_pay"])
    b = (d["group"] == "B").astype(int)
    raw = d.loc[b == 0, "log_pay"].mean() - d.loc[b == 1, "log_pay"].mean()
    X = pd.get_dummies(d[["level", "job_family", "location"]], drop_first=True, dtype=float)
    X["tenure_years"] = d["tenure_years"]
    X["group_b"] = b
    fit = sm.OLS(d["log_pay"], sm.add_constant(X)).fit(cov_type="HC3")
    ci = fit.conf_int().loc["group_b"]
    cells = d.groupby(["group", "level", "job_family"]).size()
    return {"raw_gap_pct": float(raw * 100), "adjusted_gap_pct": float(-fit.params["group_b"] * 100),
            "interval_pct": [float(-ci[1] * 100), float(-ci[0] * 100)],
            "explained_share": float((raw + fit.params["group_b"]) / raw), "r_squared": float(fit.rsquared),
            "cells_suppressed": int((cells < 5).sum()), "excluded_nonpositive": int((df["base_pay"] <= 0).sum())}


def check(result: dict) -> None:
    tol = TRUTH["tolerance_pp"]
    assert abs(result["raw_gap_pct"] - TRUTH["raw_gap_pct"]) <= tol, result["raw_gap_pct"]
    assert abs(result["adjusted_gap_pct"] - TRUTH["adjusted_gap_pct"]) <= tol, result["adjusted_gap_pct"]
    lo, hi = result["interval_pct"]
    assert lo <= TRUTH["adjusted_gap_pct"] <= hi and lo > 0, result["interval_pct"]
    assert 0.5 < result["explained_share"] < 0.9 and 0.7 < result["r_squared"] < 0.99, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``dimension`` is many:
#: level binds the placeholder, job_family and location are named.
ROLES = {"measure": "base_pay", "arm": "group", "dimension": "level", "tenure": "tenure_years", "unit_id": "employee_id"}
SQL_PARAMS: dict = {}


def _expect_decomposition(out, ref) -> None:
    row = out.iloc[0]
    assert abs(float(row["raw_gap_pct"]) - ref["raw_gap_pct"]) <= 0.05, row.to_dict()
    # the within-cell gap is the regression's adjusted gap without the tenure control: close, not equal
    assert abs(float(row["within_cell_gap_pct"]) - ref["adjusted_gap_pct"]) <= 2.0, row.to_dict()


def _expect_cell_sizes(out, ref) -> None:
    assert int(out["n"].isna().sum()) == ref["cells_suppressed"]


SQL_EXPECT = {"decomposition": _expect_decomposition, "cell_sizes": _expect_cell_sizes}
