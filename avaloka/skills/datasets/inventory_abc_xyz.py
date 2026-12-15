"""Weekly demand for 120 SKUs with planted ABC and XYZ classes.

Ten A-class SKUs are given steady demand (AX), twenty C-class SKUs erratic demand
(CZ); the remaining SKUs are spread across the other cells. Value is units ×
unit cost over 52 weeks; the generator makes the value ranks match the planted
ABC letters.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_SKUS, N_WEEKS = 120, 52
TRUTH = {"skus": 120, "min_correct": 110, "ax_count": 10, "cz_count": 20}
ABC_CUTS = (0.80, 0.95)
XYZ_CUTS = (0.5, 1.0)

# (abc, xyz, count): 120 SKUs
PLAN = [("A", "X", 10), ("A", "Y", 6), ("B", "X", 12), ("B", "Y", 14), ("B", "Z", 8),
        ("C", "X", 10), ("C", "Y", 40), ("C", "Z", 20)]
MEAN_UNITS = {"A": 400.0, "B": 136.0, "C": 63.0}
UNIT_COST = {"A": 25.0, "B": 8.0, "C": 3.0}
CV_TARGET = {"X": 0.2, "Y": 0.7, "Z": 1.8}
#: Value multiplier per cell. The means put A at ~78% of value, B at ~16% and C at
#: ~6%, so the 80% cutoff falls inside the BZ band and the 95% cutoff inside the
#: ten-SKU CX band: a SKU that crosses a cutoff by sampling noise is never an AX or
#: a CZ, the two cells whose counts are the planted truth, and at most ~10 SKUs sit
#: on a boundary at all.
VALUE_SCALE = {"AX": 1.2, "AY": 1.0, "BX": 0.8, "BY": 1.0, "BZ": 1.3, "CX": 2.3, "CY": 0.9, "CZ": 0.7}


def _weekly(r: np.random.Generator, mean: float, cv: float) -> np.ndarray:
    if cv < 1.0:
        return np.clip(r.normal(mean, mean * cv, N_WEEKS), 0, None).round()
    # erratic: mostly zero weeks with occasional large orders
    p = 1 / (1 + cv ** 2)
    hits = r.random(N_WEEKS) < p
    return np.where(hits, r.gamma(2.0, mean / p / 2.0, N_WEEKS), 0.0).round()


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows, k = [], 0
    weeks = pd.date_range("2025-12-01", periods=N_WEEKS, freq="W-MON")
    for abc, xyz, count in PLAN:
        for _ in range(count):
            k += 1
            units = _weekly(r, MEAN_UNITS[abc] * VALUE_SCALE[abc + xyz] * r.uniform(0.95, 1.05), CV_TARGET[xyz])
            cost = round(UNIT_COST[abc] * r.uniform(0.9, 1.1), 2)
            for w, u in zip(weeks, units):
                if u > 0:                     # a week without sales is absent, as in a real export
                    rows.append((f"SKU{k:04d}", w, int(u), cost))
    return pd.DataFrame(rows, columns=["sku", "week", "units", "unit_cost"])


def planted_classes() -> dict[str, str]:
    out, k = {}, 0
    for abc, xyz, count in PLAN:
        for _ in range(count):
            k += 1
            out[f"SKU{k:04d}"] = abc + xyz
    return out


def reference(df: pd.DataFrame) -> dict:
    weeks = pd.date_range(df["week"].min(), df["week"].max(), freq="W-MON")
    pivot = df.pivot_table(index="sku", columns="week", values="units", aggfunc="sum").reindex(columns=weeks)
    span = pivot.notna().cumsum(axis=1).gt(0) & pivot.iloc[:, ::-1].notna().cumsum(axis=1).iloc[:, ::-1].gt(0)
    filled = pivot.where(~span, pivot.fillna(0.0))
    history = span.sum(axis=1)
    cost = df.groupby("sku")["unit_cost"].first()
    value = (filled.sum(axis=1) * cost).sort_values(ascending=False)
    share = value.cumsum() / value.sum()
    abc = pd.Series(np.where(share <= ABC_CUTS[0], "A", np.where(share <= ABC_CUTS[1], "B", "C")), index=value.index)
    cv = filled.std(axis=1, ddof=1) / filled.mean(axis=1)
    xyz = pd.Series(np.where(cv < XYZ_CUTS[0], "X", np.where(cv < XYZ_CUTS[1], "Y", "Z")), index=cv.index)
    classes = (abc + xyz.reindex(abc.index)).where(history.reindex(abc.index) >= 8, "new")
    counts = classes.value_counts().to_dict()
    planted = planted_classes()
    correct = sum(classes.get(s) == c for s, c in planted.items())
    return {"skus": int(len(classes)), "correct": int(correct), "ax_count": int(counts.get("AX", 0)),
            "cz_count": int(counts.get("CZ", 0)), "new": int(counts.get("new", 0)), "cells": counts,
            "cutoffs": {"abc": list(ABC_CUTS), "xyz": list(XYZ_CUTS)}}


def check(result: dict) -> None:
    assert result["skus"] == TRUTH["skus"] and result["correct"] >= TRUTH["min_correct"], result
    assert result["ax_count"] == TRUTH["ax_count"] and result["cz_count"] == TRUTH["cz_count"], result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "sku", "measure": "units", "timestamp": "week", "price": "unit_cost"}
SQL_PARAMS: dict = {}


def _expect_abc(out, ref) -> None:
    cells = (out["abc"] + out["xyz"]).value_counts()
    assert int(cells.get("AX", 0)) == ref["ax_count"] and int(cells.get("CZ", 0)) == ref["cz_count"], cells.to_dict()
    assert len(out) == ref["skus"]


SQL_EXPECT = {"abc": _expect_abc}
