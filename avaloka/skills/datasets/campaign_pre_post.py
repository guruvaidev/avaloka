"""Two years of weekly signups with a seasonal step and a launch in the second year.

The weeks after the launch run 15 % above the weeks before it in both years,
because of the season; the launch adds about 6 % on top, so the raw pre/post
lift reads 22 % and only the same-weeks-last-year control shows what the
campaign itself did.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
WEEKS, LEVEL, WINDOW = 104, 20000.0, 6
LAUNCH_WEEK = 92                                       # 0-based index of the first post week
SEASONAL_STEP, CAMPAIGN = 1.15, 1.22 / 1.15
TRUTH = {"raw_lift_pct": 22, "seasonal_lift_pct": 15, "adjusted_lift_pct": 7, "wording": "associational"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    weeks = pd.date_range("2024-09-02", periods=WEEKS, freq="W-MON")
    woy = np.arange(WEEKS) % 52
    post_woy = (LAUNCH_WEEK % 52 + np.arange(WINDOW)) % 52
    season = np.where(np.isin(woy, post_woy), SEASONAL_STEP, 1.0)
    campaign = np.where(np.arange(WEEKS) >= LAUNCH_WEEK, CAMPAIGN, 1.0)
    signups = r.poisson(LEVEL * season * campaign)
    return pd.DataFrame({"week": weeks, "signups": signups, "launched": np.arange(WEEKS) >= LAUNCH_WEEK})


def reference(df: pd.DataFrame, window: int = WINDOW) -> dict:
    d = df.sort_values("week").reset_index(drop=True)
    launch = int(d.index[d["launched"]][0])
    assert window >= 4 and launch - window - 52 >= 0, "need equal windows of ≥ 4 weeks and a year of history"
    pre, post = d.loc[launch - window:launch - 1, "signups"].sum(), d.loc[launch:launch + window - 1, "signups"].sum()
    pre_ly = d.loc[launch - window - 52:launch - 53, "signups"].sum()
    post_ly = d.loc[launch - 52:launch - 52 + window - 1, "signups"].sum()
    raw = float(post / pre - 1)
    seasonal = float(post_ly / pre_ly - 1)
    return {"pre": int(pre), "post": int(post), "raw_lift_pct": round(raw * 100, 2),
            "seasonal_lift_pct": round(seasonal * 100, 2),
            "adjusted_lift_pct": round((raw - seasonal) * 100, 2),
            "ratio_adjusted_lift_pct": round(((1 + raw) / (1 + seasonal) - 1) * 100, 2),
            "window_weeks": window, "wording": "associational"}


def check(result: dict) -> None:
    assert abs(result["raw_lift_pct"] - TRUTH["raw_lift_pct"]) <= 1.5, result
    assert abs(result["seasonal_lift_pct"] - TRUTH["seasonal_lift_pct"]) <= 1.5, result
    assert abs(result["adjusted_lift_pct"] - TRUTH["adjusted_lift_pct"]) <= 1.5, result
    assert result["wording"] == TRUTH["wording"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"timestamp": "week", "measure": "signups", "arm": "launched"}
_WEEKS = generate()["week"]
SQL_PARAMS = {"pre_start": _WEEKS.iloc[LAUNCH_WEEK - WINDOW].to_pydatetime(),
              "launch": _WEEKS.iloc[LAUNCH_WEEK].to_pydatetime(),
              "post_end": (_WEEKS.iloc[LAUNCH_WEEK] + pd.Timedelta(weeks=WINDOW)).to_pydatetime()}


def _expect_seasonal_control(out, ref) -> None:
    tot = out.set_index("window")["total"]
    lift = 100 * (tot["post_last_year"] / tot["pre_last_year"] - 1)
    assert abs(lift - ref["seasonal_lift_pct"]) < 0.05, (lift, ref["seasonal_lift_pct"])


SQL_EXPECT = {"seasonal_control": _expect_seasonal_control}
