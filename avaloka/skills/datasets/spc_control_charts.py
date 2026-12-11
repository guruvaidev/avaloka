"""200 subgroups of five readings: a mean shift at subgroup 140 and two isolated outliers.

Phase I is the first 100 subgroups (limits from 50 are noisy enough to false-alarm). The shift is 1.8 σ of the subgroup mean, which
a single 3σ point rarely catches but eight-in-a-row (WE4) finds within ten
subgroups; the two outliers at subgroups 60 and 110 are 6 σ_x̄ single points for
WE1. WE4 alone has an in-control run length of about 128 subgroups, so an
occasional false run before the shift is expected and is reported as such.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.tsa.stattools import acf

from ._common import as_dataset, rng

SEED = 20261129
N_SUBGROUPS, SUBGROUP_SIZE = 200, 5
MU, SIGMA = 10.0, 0.1
SHIFT_AT, SHIFT_SIZE = 140, 1.8 * SIGMA / np.sqrt(SUBGROUP_SIZE)      # 1.8 σ of the subgroup mean
OUTLIERS = [60, 110]
SPEC = (9.6, 10.4)                       # customer specification limits (asked, never inferred)
TRUTH = {"shift_at_subgroup": 140, "shift_detect_within": 10, "outlier_subgroups": [60, 110],
         "cpk_phase_one_range": [1.1, 1.55]}         # true Cpk is 0.4 / (3 × 0.1) = 1.33
A2, D3, D4, D2 = 0.577, 0.0, 2.114, 2.326       # n = 5 control-chart constants


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    t0 = pd.Timestamp("2026-09-01 06:00")
    for k in range(1, N_SUBGROUPS + 1):
        mean = MU + (SHIFT_SIZE if k >= SHIFT_AT else 0.0)
        x = r.normal(mean, SIGMA, SUBGROUP_SIZE)
        if k in OUTLIERS:
            x += 6.0 * SIGMA / np.sqrt(SUBGROUP_SIZE)        # the subgroup mean jumps 6 σ_x̄
        for j, v in enumerate(x):
            rows.append((k, t0 + pd.Timedelta(minutes=30 * (k - 1) + j), round(float(v), 4)))
    return pd.DataFrame(rows, columns=["subgroup", "timestamp", "diameter_mm"])


def reference(df: pd.DataFrame, phase_one: int = 100, spec: tuple[float, float] = SPEC) -> dict:
    g = df.groupby("subgroup")["diameter_mm"].agg(xbar="mean", rng=lambda s: s.max() - s.min(), n="count")
    constant_n = g["n"].nunique() == 1
    p1 = g.iloc[:phase_one]
    centre, rbar = p1["xbar"].mean(), p1["rng"].mean()
    ucl, lcl = centre + A2 * rbar, centre - A2 * rbar
    sigma_within = rbar / D2
    lag1 = float(acf(g["xbar"].to_numpy(), nlags=1, fft=False)[1])
    we1 = [int(k) for k, v in g["xbar"].items() if v > ucl or v < lcl]
    side = np.sign(g["xbar"].to_numpy() - centre)
    fires = []
    for i in range(7, len(side)):
        window = side[i - 7:i + 1]
        if np.all(window == window[0]) and window[0] != 0:
            fires.append(int(g.index[i]))
    # consecutive fires are one run: a run's start is the subgroup where WE4 first fired
    runs = [k for j, k in enumerate(fires) if j == 0 or k != fires[j - 1] + 1]
    # a shift keeps the process on one side after the rule fires; a chance run does not
    pos = {int(k): i for i, k in enumerate(g.index)}
    sustained = [k for k in runs
                 if (side[pos[k] + 1: pos[k] + 21] == side[pos[k]]).mean() >= 0.75 and pos[k] + 21 <= len(side)]
    first_run = sustained[0] if sustained else (runs[0] if runs else None)
    cp = (spec[1] - spec[0]) / (6 * sigma_within)
    cpk = min(spec[1] - centre, centre - spec[0]) / (3 * sigma_within)
    return {"centre": float(centre), "ucl": float(ucl), "lcl": float(lcl), "constant_subgroup_size": bool(constant_n),
            "lag1_acf": lag1, "autocorrelated": lag1 > 0.5, "we1_subgroups": we1, "we4_runs": runs,
            "we4_sustained_from": first_run, "we4_short_runs": [k for k in runs if k not in sustained],
            "shift_start_estimate": (first_run - 7) if first_run else None, "cp": float(cp), "cpk": float(cpk),
            "rules": ["WE1 beyond 3 sigma", "WE4 eight consecutive one side"]}


def check(result: dict) -> None:
    assert result["constant_subgroup_size"] and not result["autocorrelated"], result
    shift = TRUTH["shift_at_subgroup"]
    # both outliers fire WE1 before the shift; estimated 3σ limits false-alarm on about one point in
    # a hundred, so up to two other pre-shift points are tolerated. After the shift, 3σ points are
    # the shift itself.
    pre = [k for k in result["we1_subgroups"] if k < shift]
    assert set(TRUTH["outlier_subgroups"]) <= set(pre) and len(pre) <= 4, result["we1_subgroups"]
    first = result["we4_sustained_from"]
    assert first is not None and shift <= first <= shift + TRUTH["shift_detect_within"], result
    assert len(result["we4_short_runs"]) <= 2, result["we4_short_runs"]          # WE4's own false-alarm rate
    lo, hi = TRUTH["cpk_phase_one_range"]
    assert lo <= result["cpk"] <= hi, result["cpk"]


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "diameter_mm", "timestamp": "timestamp", "unit_id": "subgroup"}
SQL_PARAMS = {"phase_one_subgroups": 100, "lsl": SPEC[0], "usl": SPEC[1]}


def _expect_capability(out, ref) -> None:
    lo, hi = TRUTH["cpk_phase_one_range"]
    assert lo <= float(out["cpk"].iloc[0]) <= hi, out.to_dict("records")


def _expect_rules(out, ref) -> None:
    we1 = set(out.loc[out["we1"], "subgroup"].astype(int))
    assert set(TRUTH["outlier_subgroups"]) <= we1, sorted(we1)
    we4 = out.loc[out["we4"], "subgroup"].astype(int)
    shift = TRUTH["shift_at_subgroup"]
    assert ((we4 >= shift) & (we4 <= shift + TRUTH["shift_detect_within"])).any(), sorted(we4)


SQL_EXPECT = {"capability": _expect_capability, "rules": _expect_rules}
