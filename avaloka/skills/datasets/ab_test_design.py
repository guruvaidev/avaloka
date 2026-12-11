"""Twenty-six weeks of visitors and conversions at a planted 5 % baseline.

The design question is how many visitors per arm detect a 0.5-point absolute
lift at 80 % power and two-sided alpha 0.05, and how many whole weeks that
takes at the planted traffic of 20,000 visitors a week.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
WEEKS, VISITORS_PER_WEEK, BASELINE = 26, 20_000, 0.05
TRUTH = {"baseline_rate": 0.05, "mde_abs": 0.005, "n_per_arm": 31234, "weeks": 4}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    weeks = pd.date_range("2025-10-06", periods=WEEKS, freq="W-MON")
    visitors = r.poisson(VISITORS_PER_WEEK, WEEKS)
    conversions = r.binomial(visitors, BASELINE)
    return pd.DataFrame({"week": weeks, "visitors": visitors, "conversions": conversions})


def reference(df: pd.DataFrame, mde_abs: float = 0.005, power: float = 0.8, alpha: float = 0.05,
              one_sided: bool = False) -> dict:
    from statsmodels.stats.power import NormalIndPower

    p1 = float(df["conversions"].sum() / df["visitors"].sum())
    p2 = p1 + mde_abs
    h = 2 * math.asin(math.sqrt(p2)) - 2 * math.asin(math.sqrt(p1))       # Cohen's h
    n = NormalIndPower().solve_power(effect_size=h, alpha=alpha, power=power, ratio=1.0,
                                     alternative="larger" if one_sided else "two-sided")
    weekly = float(df["visitors"].mean())
    weeks = max(1, math.ceil(2 * n / weekly))                              # whole weekly cycles
    return {"baseline_rate": round(p1, 4), "mde_abs": mde_abs, "n_per_arm": int(math.ceil(n)),
            "weekly_traffic": round(weekly), "weeks": weeks, "alpha": alpha, "power": power,
            "one_sided": one_sided}


def check(result: dict) -> None:
    assert abs(result["baseline_rate"] - TRUTH["baseline_rate"]) < 0.002, result
    assert abs(result["n_per_arm"] - TRUTH["n_per_arm"]) <= 0.03 * TRUTH["n_per_arm"], result["n_per_arm"]
    assert result["weeks"] == TRUTH["weeks"], result["weeks"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"timestamp": "week", "measure": "conversions"}
SQL_PARAMS: dict = {}


def _expect_baseline(out, ref) -> None:
    row = out.iloc[0]
    assert abs(row["baseline_rate"] - ref["baseline_rate"]) < 5e-4, row.to_dict()
    assert abs(row["weekly_traffic"] - ref["weekly_traffic"]) < 1


SQL_EXPECT = {"baseline": _expect_baseline}
