"""A pilot: 3,000 users per arm, 4.0% control conversion, 4.6% treatment.

Exactly 120 and 138 conversions are planted so the observed rates are exact. The
skill must find the pilot under-powered for its own observed lift and give the
n per arm that reaches 80% power for a 0.6-point MDE.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.stats.power import NormalIndPower
from statsmodels.stats.proportion import proportion_confint, proportion_effectsize

from ._common import as_dataset, rng

SEED = 20261129
N_PER_ARM = 3000
TRUTH = {"baseline_rate": 0.04, "pilot_lift_pp": 0.6, "n_per_arm": 3000, "underpowered": True,
         "required_n_range": [14000, 20000]}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    control = np.zeros(N_PER_ARM, dtype=int)
    control[r.choice(N_PER_ARM, 120, replace=False)] = 1          # 4.0%
    treatment = np.zeros(N_PER_ARM, dtype=int)
    treatment[r.choice(N_PER_ARM, 138, replace=False)] = 1        # 4.6%
    df = pd.DataFrame({"user_id": np.arange(1, 2 * N_PER_ARM + 1),
                       "variant": ["control"] * N_PER_ARM + ["treatment"] * N_PER_ARM,
                       "converted": np.concatenate([control, treatment])})
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame, mde_pp: float = 0.6, alpha: float = 0.05) -> dict:
    arms = df.groupby("variant")["converted"].agg(["count", "sum", "mean"])
    control = arms.loc["control"]
    p0 = float(control["mean"])
    wilson = proportion_confint(int(control["sum"]), int(control["count"]), method="wilson")
    observed = arms["mean"].max() - p0
    n = int(arms["count"].min())
    power = NormalIndPower()
    post_hoc = float(power.power(proportion_effectsize(p0 + observed, p0), nobs1=n, alpha=alpha, ratio=1.0))
    mde_power = float(power.power(proportion_effectsize(p0 + mde_pp / 100, p0), nobs1=n, alpha=alpha, ratio=1.0))
    required = float(power.solve_power(proportion_effectsize(p0 + mde_pp / 100, p0), power=0.8, alpha=alpha, ratio=1.0))
    return {"baseline_rate": p0, "baseline_wilson": [float(wilson[0]), float(wilson[1])], "n_per_arm": n,
            "observed_lift_pp": float(observed * 100), "post_hoc_power": post_hoc, "power_at_mde": mde_power,
            "mde_pp": mde_pp, "underpowered": bool(mde_power < 0.8), "required_n_per_arm": int(np.ceil(required)),
            "alpha": alpha, "alternative": "two-sided"}


def check(result: dict) -> None:
    assert abs(result["baseline_rate"] - TRUTH["baseline_rate"]) < 1e-9, result
    assert abs(result["observed_lift_pp"] - TRUTH["pilot_lift_pp"]) < 1e-6, result
    assert result["n_per_arm"] == TRUTH["n_per_arm"], result
    assert result["underpowered"] is TRUTH["underpowered"] and result["post_hoc_power"] < 0.5, result
    lo, hi = TRUTH["required_n_range"]
    assert lo <= result["required_n_per_arm"] <= hi, result
    assert result["baseline_wilson"][0] < TRUTH["baseline_rate"] < result["baseline_wilson"][1], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"arm": "variant", "outcome": "converted"}
SQL_PARAMS: dict = {}


def _expect_arm_rates(out, ref) -> None:
    assert len(out) == 2 and (out["n"] == ref["n_per_arm"]).all()
    assert abs(float(out["rate"].min()) - ref["baseline_rate"]) < 1e-9
    assert abs((out["rate"].max() - out["rate"].min()) * 100 - ref["observed_lift_pp"]) < 1e-9


SQL_EXPECT = {"arm_rates": _expect_arm_rates}
