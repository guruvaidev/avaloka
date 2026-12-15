"""A finished two-arm test with a planted 1.2-point lift and an under-powered segment.

Twelve thousand users an arm at a 10 % control rate, assigned by a fair coin
so the sample-ratio check passes. The ``enterprise`` segment has about 300
users an arm: its readout must carry a small_n caveat, because its power for
the same lift is far below 0.8.
"""

from __future__ import annotations

import math

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_USERS, CONTROL_RATE, LIFT = 24_000, 0.10, 0.012
TRUTH = {"lift_pp": 1.2, "srm_passes": True, "powered": True, "underpowered_segment": "enterprise"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    arm = np.where(r.random(N_USERS) < 0.5, "treatment", "control")
    segment = np.where(r.random(N_USERS) < 0.025, "enterprise", "smb")
    rate = np.where(arm == "treatment", CONTROL_RATE + LIFT, CONTROL_RATE)
    converted = (r.random(N_USERS) < rate).astype(int)
    return pd.DataFrame({"user_id": np.arange(1, N_USERS + 1), "arm": arm, "segment": segment,
                         "converted": converted})


def _power(p1: float, p2: float, n: float, alpha: float = 0.05) -> float:
    from statsmodels.stats.power import NormalIndPower
    h = 2 * math.asin(math.sqrt(p2)) - 2 * math.asin(math.sqrt(p1))
    return float(NormalIndPower().power(effect_size=abs(h), nobs1=n, alpha=alpha, ratio=1.0))


def reference(df: pd.DataFrame, planted_mde: float = LIFT, srm_p: float = 0.001, alpha: float = 0.05) -> dict:
    from scipy.stats import chi2_contingency
    from statsmodels.stats.proportion import proportion_confint, proportions_ztest

    counts = df["arm"].value_counts()
    n_c, n_t = int(counts["control"]), int(counts["treatment"])
    _, p_srm, _, _ = chi2_contingency([[n_c, n_t], [(n_c + n_t) / 2] * 2])
    if p_srm < srm_p:
        return {"srm_passes": False, "srm_p": float(p_srm)}

    def readout(d: pd.DataFrame) -> dict:
        g = d.groupby("arm")["converted"].agg(["sum", "count"])
        pc, pt = g.loc["control", "sum"] / g.loc["control", "count"], g.loc["treatment", "sum"] / g.loc["treatment", "count"]
        diff = pt - pc
        se = math.sqrt(pc * (1 - pc) / g.loc["control", "count"] + pt * (1 - pt) / g.loc["treatment", "count"])
        _, p = proportions_ztest([g.loc["treatment", "sum"], g.loc["control", "sum"]],
                                 [g.loc["treatment", "count"], g.loc["control", "count"]])
        n_min = int(g["count"].min())
        return {"control_rate": round(float(pc), 4), "treatment_rate": round(float(pt), 4),
                "lift_pp": round(float(diff * 100), 3),
                "ci_pp": [round(float((diff - 1.96 * se) * 100), 3), round(float((diff + 1.96 * se) * 100), 3)],
                "p_value": float(p), "n_per_arm_min": n_min,
                "power_at_planted_mde": round(_power(pc, pc + planted_mde, n_min, alpha), 3)}

    overall = readout(df)
    segments = {s: readout(g) for s, g in df.groupby("segment") if g["arm"].value_counts().min() >= 30}
    for s in segments.values():
        s["small_n"] = s["power_at_planted_mde"] < 0.8
    return {"srm_passes": True, "srm_p": float(p_srm), "arms": {"control": n_c, "treatment": n_t},
            "overall": overall, "powered": overall["power_at_planted_mde"] >= 0.8, "segments": segments,
            "wording": "effect"}


def check(result: dict) -> None:
    assert result["srm_passes"] is TRUTH["srm_passes"], result
    lo, hi = result["overall"]["ci_pp"]
    assert lo <= TRUTH["lift_pp"] <= hi, result["overall"]
    assert result["powered"] is TRUTH["powered"], result["overall"]
    seg = result["segments"][TRUTH["underpowered_segment"]]
    assert seg["small_n"] and seg["power_at_planted_mde"] < 0.5, seg


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"arm": "arm", "outcome": "converted", "unit_id": "user_id", "dimension": "segment"}
SQL_PARAMS = {"min_arm_n": 30}


def _expect_segments(out, ref) -> None:
    for seg, r in ref["segments"].items():
        rows = out[out["segment"] == seg].set_index("arm")
        assert abs(rows.loc["control", "rate"] - r["control_rate"]) < 1e-3
        assert abs(rows.loc["treatment", "rate"] - r["treatment_rate"]) < 1e-3
    assert out.groupby("segment")["n"].sum().sum() == sum(ref["arms"].values())


SQL_EXPECT = {"segments": _expect_segments}
