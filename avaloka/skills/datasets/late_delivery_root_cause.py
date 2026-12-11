"""Shipments with a planted late-delivery hot spot.

Carrier B on the cross-dock lane on Tuesdays runs at three times the base late
rate and is given enough volume that the cell carries about a third of all
late deliveries. Every other cell is at the base rate.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N = 5000
BASE_RATE = 0.06
TRUTH = {"carrier": "B", "lane": "cross_dock", "weekday": "Tue", "share_of_late": 0.33, "rate_ratio_min": 2.5}
CARRIERS = ["A", "B", "C"]
LANES = ["direct", "cross_dock", "regional"]
WEEKDAYS = ["Mon", "Tue", "Wed", "Thu", "Fri"]
HOT_SHARE = 0.14          # share of shipments in the hot cell; at 3x the base rate that is ~1/3 of lates


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    n_hot = int(N * HOT_SHARE)
    n_rest = N - n_hot
    carrier = np.concatenate([np.full(n_hot, "B"), r.choice(CARRIERS, n_rest)])
    lane = np.concatenate([np.full(n_hot, "cross_dock"), r.choice(LANES, n_rest)])
    weekday = np.concatenate([np.full(n_hot, "Tue"), r.choice(WEEKDAYS, n_rest)])
    hot = (carrier == "B") & (lane == "cross_dock") & (weekday == "Tue")
    # exact late counts per side, placed at random, so the planted share is not a coin flip
    late = np.zeros(N, dtype=int)
    for mask, rate in ((hot, BASE_RATE * 3.0), (~hot, BASE_RATE)):
        idx = np.flatnonzero(mask)
        late[r.choice(idx, int(round(rate * len(idx))), replace=False)] = 1
    df = pd.DataFrame({"shipment_id": np.arange(1, N + 1), "carrier": carrier, "lane": lane,
                       "weekday": weekday, "late": late})
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    factors = ["carrier", "lane", "weekday"]
    one_factor = {f: df.groupby(f)["late"].mean().round(4).to_dict() for f in factors}
    cells = df.groupby(factors)["late"].agg(n="count", late="sum").reset_index()
    small = cells[cells["n"] < 30]
    cells = cells[cells["n"] >= 30].copy()
    base = df["late"].mean()
    cells["expected"] = cells["n"] * base
    cells["residual"] = (cells["late"] - cells["expected"]) / np.sqrt(cells["expected"] * (1 - base))
    top = cells.sort_values("residual", ascending=False).iloc[0]
    in_cell = (df["carrier"] == top["carrier"]) & (df["lane"] == top["lane"]) & (df["weekday"] == top["weekday"])
    share = df.loc[in_cell, "late"].sum() / df["late"].sum()
    ratio = df.loc[in_cell, "late"].mean() / df.loc[~in_cell, "late"].mean()
    table = pd.crosstab(df["carrier"], df["lane"], values=df["late"], aggfunc="sum")
    chi2, p, _, expected = stats.chi2_contingency(table.to_numpy())
    return {"carrier": str(top["carrier"]), "lane": str(top["lane"]), "weekday": str(top["weekday"]),
            "share_of_late": float(share), "rate_ratio": float(ratio), "chi2_p": float(p),
            "expected_ok": bool(expected.min() >= 5), "cells_merged": int(len(small)),
            "one_factor": one_factor}


def check(result: dict) -> None:
    assert (result["carrier"], result["lane"], result["weekday"]) == (TRUTH["carrier"], TRUTH["lane"], TRUTH["weekday"]), result
    assert abs(result["share_of_late"] - TRUTH["share_of_late"]) <= 0.04, result
    assert result["rate_ratio"] >= TRUTH["rate_ratio_min"], result
    assert result["expected_ok"] and result["chi2_p"] < 0.01, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``dimension`` is many:
#: carrier binds the placeholder, lane and weekday are named.
ROLES = {"outcome": "late", "dimension": "carrier", "unit_id": "shipment_id"}
SQL_PARAMS: dict = {}


def _expect_residuals(out, ref) -> None:
    top = out.iloc[0]
    assert (top["carrier"], top["lane"], top["weekday"]) == (ref["carrier"], ref["lane"], ref["weekday"]), top.to_dict()
    assert abs(float(top["share_of_late"]) - ref["share_of_late"]) <= 0.02
    assert float(top["rate_ratio"]) >= TRUTH["rate_ratio_min"]


def _expect_cells(out, ref) -> None:
    assert (out["shipments"] >= 30).all()


SQL_EXPECT = {"residuals": _expect_residuals, "cells": _expect_cells}
