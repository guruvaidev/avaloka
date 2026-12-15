"""Stage events for two segments through a five-stage funnel; mobile leaks at one step.

Desktop converts stage to stage at the planted rates; mobile matches except
at the third step (add_to_cart → checkout), which is 20 points lower. Some
users fire the same stage event twice, so counting events instead of distinct
users overstates every stage.
"""

from __future__ import annotations

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
STAGES = ["visit", "view_product", "add_to_cart", "checkout", "purchase"]
RATES = {"desktop": [0.6, 0.5, 0.7, 0.8], "mobile": [0.6, 0.5, 0.5, 0.8]}
N_USERS = 1200
TRUTH = {"leaking_step": 3, "leaking_segment": "mobile", "gap_pp": 20, "step_rates_desktop": [0.6, 0.5, 0.7, 0.8]}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows, uid = [], 1
    t0 = pd.Timestamp("2026-03-01")
    for segment, rates in RATES.items():
        for _ in range(N_USERS):
            ts = t0 + pd.Timedelta(minutes=int(r.integers(0, 60 * 24 * 30)))
            for k, stage in enumerate(STAGES):
                if k > 0 and r.random() >= rates[k - 1]:
                    break
                rows.append((uid, segment, stage, ts))
                if r.random() < 0.15:                         # a duplicate event
                    rows.append((uid, segment, stage, ts + pd.Timedelta(seconds=5)))
                ts += pd.Timedelta(minutes=int(r.integers(1, 20)))
            uid += 1
    return pd.DataFrame(rows, columns=["user_id", "segment", "stage", "event_time"])


def reference(df: pd.DataFrame, stages: list[str] = STAGES, alpha: float = 0.05) -> dict:
    from statsmodels.stats.proportion import proportions_ztest

    users = df.groupby(["segment", "stage"])["user_id"].nunique().unstack("stage")[stages]
    rates = {seg: [float(users.loc[seg, stages[k + 1]] / users.loc[seg, stages[k]]) for k in range(len(stages) - 1)]
             for seg in users.index}
    segs = list(users.index)
    gaps = [abs(rates[segs[0]][k] - rates[segs[1]][k]) for k in range(len(stages) - 1)]
    k = max(range(len(gaps)), key=gaps.__getitem__)
    count = [int(users.loc[s, stages[k + 1]]) for s in segs]
    nobs = [int(users.loc[s, stages[k]]) for s in segs]
    _, p = proportions_ztest(count, nobs)
    leaking = min(segs, key=lambda s: rates[s][k])
    return {"step_rates": {s: [round(x, 4) for x in v] for s, v in rates.items()},
            "leaking_step": k + 1, "leaking_segment": leaking, "gap_pp": round(gaps[k] * 100, 1),
            "p_value": float(p), "p_adjusted": float(min(1.0, p * len(gaps))), "alpha": alpha,
            "users_per_stage": users.astype(int).to_dict("index")}


def check(result: dict) -> None:
    assert result["leaking_step"] == TRUTH["leaking_step"] and result["leaking_segment"] == TRUTH["leaking_segment"], result
    assert abs(result["gap_pp"] - TRUTH["gap_pp"]) <= 6, result["gap_pp"]
    assert result["p_adjusted"] < result["alpha"], result["p_adjusted"]
    for got, want in zip(result["step_rates"]["desktop"], TRUTH["step_rates_desktop"]):
        assert abs(got - want) <= 0.06, (got, want)


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "user_id", "stage": "stage", "dimension": "segment", "timestamp": "event_time"}
SQL_PARAMS: dict = {}


def _expect_step_rates(out, ref) -> None:
    for seg, rates in ref["step_rates"].items():
        got = out[out["segment"] == seg].sort_values("step")["step_rate"].round(4).tolist()
        assert got == rates, (seg, got, rates)


SQL_EXPECT = {"step_rates": _expect_step_rates}
