"""Forty campaigns on a 30-day flight, observed after 15 complete days.

Daily spend is budget/30 with noise for on-pace campaigns. Six campaigns spend at
1.5× the pace (projected over budget, so they exhaust early), five at 0.6× (under
pacing). Campaign C07 is the fastest, so it exhausts first. Two campaigns have
only two complete days so the too-early guard has work; one row for the current
(partial) day is planted so the exclusion matters.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_CAMPAIGNS, FLIGHT_DAYS, OBSERVED_DAYS = 40, 30, 15
BAND, WINDOW, MIN_DAYS = 0.10, 7, 3
TRUTH = {"over_pacing": 6, "under_pacing": 5, "earliest_exhaustion": "C07"}
START = pd.Timestamp("2026-10-01")
TODAY = START + pd.Timedelta(days=OBSERVED_DAYS)        # the partial day


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    ids = [f"C{i:02d}" for i in range(1, N_CAMPAIGNS + 1)]
    pace = np.ones(N_CAMPAIGNS)
    over = [6, 11, 18, 24, 31, 37]           # 0-based -> C07, C12, C19, C25, C32, C38
    under = [2, 9, 15, 27, 34]               # C03, C10, C16, C28, C35
    pace[over] = r.uniform(1.4, 1.6, len(over))
    pace[6] = 1.9                            # C07 exhausts first
    pace[under] = r.uniform(0.5, 0.7, len(under))
    budgets = np.round(r.uniform(5_000, 50_000, N_CAMPAIGNS), -2)
    late_start = {38, 39}                    # C39, C40 start two days before today
    rows = []
    for i, cid in enumerate(ids):
        first_day = OBSERVED_DAYS - 2 if i in late_start else 0
        for d in range(first_day, OBSERVED_DAYS + 1):          # includes the partial day
            daily = budgets[i] / FLIGHT_DAYS * pace[i] * r.uniform(0.9, 1.1)
            if d == OBSERVED_DAYS:
                daily *= 0.3                                    # partial day
            rows.append((cid, START + pd.Timedelta(days=d), round(float(daily), 2),
                         START, START + pd.Timedelta(days=FLIGHT_DAYS - 1), float(budgets[i]),
                         "linear"))
    return pd.DataFrame(rows, columns=["campaign_id", "date", "spend", "flight_start", "flight_end",
                                       "budget", "pacing_curve"])


def reference(df: pd.DataFrame, today: pd.Timestamp = TODAY) -> dict:
    """Spend-to-date on complete days, 7-day run rate, projection, ±10% band, too-early rule."""
    complete = df[df["date"] < today]
    out = []
    for cid, g in complete.groupby("campaign_id"):
        g = g.sort_values("date")
        budget = float(g["budget"].iloc[0])
        end = g["flight_end"].iloc[0]
        days = len(g)
        if days < MIN_DAYS:
            out.append((cid, "too_early", None))
            continue
        tail = g.tail(WINDOW)
        cum = tail["spend"].cumsum().to_numpy()
        rate = float(np.polyfit(np.arange(len(cum)), cum, 1)[0])
        spent = float(g["spend"].sum())
        remaining = (end - today).days + 1
        projected = spent + rate * remaining
        exhaust = today + pd.Timedelta(days=(budget - spent) / rate) if rate > 0 else None
        if projected > budget * (1 + BAND):
            flag = "over"
        elif projected < budget * (1 - BAND):
            flag = "under"
        else:
            flag = "on_pace"
        out.append((cid, flag, exhaust if flag == "over" else None))
    table = pd.DataFrame(out, columns=["campaign_id", "flag", "exhaustion"])
    over = table[table["flag"] == "over"].dropna(subset=["exhaustion"])
    earliest = over.sort_values("exhaustion")["campaign_id"].iloc[0] if len(over) else None
    return {"over_pacing": int((table["flag"] == "over").sum()),
            "under_pacing": int((table["flag"] == "under").sum()),
            "too_early": int((table["flag"] == "too_early").sum()),
            "earliest_exhaustion": earliest}


def check(result: dict) -> None:
    assert result["over_pacing"] == TRUTH["over_pacing"], result
    assert result["under_pacing"] == TRUTH["under_pacing"], result
    assert result["earliest_exhaustion"] == TRUTH["earliest_exhaustion"], result
    assert result["too_early"] == 2, result


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "campaign_id", "timestamp": "date", "measure": "spend", "dimension": "pacing_curve"}
SQL_PARAMS = {"as_of": TODAY.date(), "front_load_factor": 1.5, "min_delivery_days": MIN_DAYS, "band_pct": BAND * 100}


def _expect_flags(out, ref) -> None:
    counts = out["flag"].value_counts()
    assert counts.get("too_early", 0) == ref["too_early"], counts.to_dict()
    # the SQL run rate is the 7-day mean, reference() the 7-day slope: the two agree within one campaign
    assert abs(counts.get("over_pacing", 0) - ref["over_pacing"]) <= 1, counts.to_dict()
    assert abs(counts.get("under_pacing", 0) - ref["under_pacing"]) <= 1, counts.to_dict()
    assert len(out) == out["campaign_id"].nunique()


SQL_EXPECT = {"flags": _expect_flags}
