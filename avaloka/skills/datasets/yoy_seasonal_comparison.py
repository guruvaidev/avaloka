"""Twenty-four months of signups where the latest month-over-month rise is mostly seasonal.

September 2026 is 22% above August 2026, but September 2025 was 15% above
August 2025, so the seasonally adjusted lift is about 7 points (as a ratio,
1.22 / 1.15 − 1 ≈ 6.1%). Counts are per month; the day-count normalisation is
reported alongside.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"raw_change_pct": 22.0, "seasonal_baseline_pct": 15.0, "adjusted_lift_pct": 7.0, "tolerance_pct": 1.5}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    idx = pd.date_range("2024-10-01", periods=24, freq="MS")
    base = 1000 + r.normal(0, 15, 24).round()
    s = pd.Series(base, index=idx)
    s["2025-08-01"], s["2025-09-01"] = 1000, 1150            # +15% last year
    s["2026-08-01"], s["2026-09-01"] = 1100, 1342            # +22% this year
    return pd.DataFrame({"month": idx, "signups": s.to_numpy().astype(int)})


def reference(df: pd.DataFrame) -> dict:
    s = df.set_index("month")["signups"].asfreq("MS")
    assert len(s) >= 13
    cur, prev = s.index[-1], s.index[-2]
    ly_cur, ly_prev = cur - pd.DateOffset(years=1), prev - pd.DateOffset(years=1)
    raw = (s[cur] / s[prev] - 1) * 100
    baseline = (s[ly_cur] / s[ly_prev] - 1) * 100
    per_day = (s[cur] / cur.days_in_month) / (s[prev] / prev.days_in_month) - 1
    return {"raw_change_pct": float(raw), "seasonal_baseline_pct": float(baseline),
            "adjusted_lift_pct": float(raw - baseline), "adjusted_ratio_pct": float(((1 + raw / 100) / (1 + baseline / 100) - 1) * 100),
            "per_day_change_pct": float(per_day * 100), "counts": {"current": int(s[cur]), "previous": int(s[prev])}}


def check(result: dict) -> None:
    tol = TRUTH["tolerance_pct"]
    assert abs(result["raw_change_pct"] - TRUTH["raw_change_pct"]) < tol, result
    assert abs(result["seasonal_baseline_pct"] - TRUTH["seasonal_baseline_pct"]) < tol, result
    assert abs(result["adjusted_lift_pct"] - TRUTH["adjusted_lift_pct"]) < tol, result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "signups", "timestamp": "month"}
SQL_PARAMS: dict = {}


def _expect_baseline(out, ref) -> None:
    r = out.iloc[0]
    raw = (r["value"] / r["previous"] - 1) * 100
    base = (r["same_period_last_year"] / r["previous_last_year"] - 1) * 100
    assert abs(raw - ref["raw_change_pct"]) < 1e-6 and abs(base - ref["seasonal_baseline_pct"]) < 1e-6
    assert int(r["value"]) == ref["counts"]["current"] and int(r["previous"]) == ref["counts"]["previous"]


SQL_EXPECT = {"baseline": _expect_baseline}
