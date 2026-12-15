"""Two years of weekly pipeline rows with three weeks missing and a partial last week.

The grain is the modal spacing of the distinct dates; a gap is an expected date
with no rows; the last period is partial when its row count is under half the
median per period (here one day of a seven-day week).
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_WEEKS = 104
MISSING = ["2024-05-06", "2024-11-18", "2025-03-03"]
TRUTH = {"gap_periods": ["2024-05-06", "2024-11-18", "2025-03-03"], "partial_last_period": True, "grain": "week"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    weeks = pd.date_range("2024-01-01", periods=N_WEEKS, freq="W-MON")
    rows = []
    for i, w in enumerate(weeks):
        if w.strftime("%Y-%m-%d") in MISSING:
            continue
        n_days = 1 if i == N_WEEKS - 1 else 7
        for d in range(n_days):
            rows.append((w + pd.Timedelta(days=d), round(float(r.normal(5000, 400)), 2)))
    return pd.DataFrame(rows, columns=["date", "pipeline_value"])


def reference(df: pd.DataFrame) -> dict:
    d = df.sort_values("date")
    period = d["date"].dt.to_period("W-SUN").dt.start_time     # Monday-start weeks
    spacing = period.drop_duplicates().diff().dropna().dt.days
    grain = {7: "week", 1: "day", 30: "month", 31: "month"}.get(int(spacing.mode().iloc[0]), "unknown")
    expected = pd.date_range(period.min(), period.max(), freq="7D")
    gaps = sorted(set(expected) - set(period))
    per_period = d.groupby(period).size()
    partial = bool(per_period.iloc[-1] < 0.5 * per_period.median())
    return {"grain": grain, "gap_periods": [g.strftime("%Y-%m-%d") for g in gaps],
            "partial_last_period": partial, "periods_present": int(per_period.size)}


def check(result: dict) -> None:
    assert result["grain"] == TRUTH["grain"], result
    assert result["gap_periods"] == TRUTH["gap_periods"], result
    assert result["partial_last_period"] is TRUTH["partial_last_period"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"timestamp": "date", "measure": "pipeline_value"}
SQL_PARAMS: dict = {}


def _expect_gaps(out, ref) -> None:
    assert sorted(str(d)[:10] for d in out["expected"]) == ref["gap_periods"]


def _expect_partial_last(out, ref) -> None:
    assert bool(out["partial"].iloc[0]) is ref["partial_last_period"]


SQL_EXPECT = {"gaps": _expect_gaps, "partial_last": _expect_partial_last}
