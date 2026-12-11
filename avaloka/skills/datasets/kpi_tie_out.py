"""Quarterly revenue from three sources that differ by two known items.

The orders export holds gross order lines and refund lines (refunds are 3 percent
of gross); the finance extract is monthly net revenue; the board pack is one
quarterly figure that excludes orders from the last two days of the quarter
(posted in October). Explaining both items leaves nothing unexplained.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"refund_share": 0.03, "timing_cutoff_days": 2, "residual_tolerance_pct": 0.1}
Q_START, Q_END = pd.Timestamp("2026-07-01"), pd.Timestamp("2026-09-30")
N_ORDERS = 2_400


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    dates = pd.DatetimeIndex(Q_START + pd.to_timedelta(r.integers(0, 92, N_ORDERS), unit="D"))
    gross = np.round(r.lognormal(5.0, 0.6, N_ORDERS), 2)
    orders = pd.DataFrame({"source": "orders_export", "kind": "gross", "entry_id": [f"O{i:05d}" for i in range(N_ORDERS)],
                           "date": dates, "amount": gross, "currency": "USD"})
    n_ref = int(round(N_ORDERS * 0.12))
    picked = r.choice(N_ORDERS, n_ref, replace=False)
    refund_amt = gross[picked] * (TRUTH["refund_share"] / 0.12)        # 3% of gross in total
    refund_amt = np.round(refund_amt, 2)
    refunds = pd.DataFrame({"source": "orders_export", "kind": "refund", "entry_id": [f"R{i:05d}" for i in picked],
                            "date": dates[picked], "amount": -refund_amt, "currency": "USD"})
    net_by_month = (pd.concat([orders, refunds]).assign(m=lambda x: x["date"].dt.to_period("M"))
                    .groupby("m")["amount"].sum())
    finance = pd.DataFrame({"source": "finance_extract", "kind": "net", "entry_id": [f"F{m}" for m in net_by_month.index],
                            "date": [m.to_timestamp() for m in net_by_month.index],
                            "amount": np.round(net_by_month.to_numpy(), 2), "currency": "USD"})
    cutoff = Q_END - pd.Timedelta(days=TRUTH["timing_cutoff_days"] - 1)
    late = pd.concat([orders, refunds])
    late_total = late.loc[late["date"] >= cutoff, "amount"].sum()
    board = pd.DataFrame({"source": "board_pack", "kind": "net", "entry_id": ["BP-Q3"], "date": [Q_START],
                          "amount": [round(float(net_by_month.sum() - late_total), 2)], "currency": "USD"})
    return pd.concat([orders, refunds, finance, board], ignore_index=True)


def reference(df: pd.DataFrame, cutoff_days: int = TRUTH["timing_cutoff_days"]) -> dict:
    assert df["currency"].nunique() == 1
    q = df[(df["date"] >= Q_START) & (df["date"] <= Q_END)]
    figures = q.groupby("source")["amount"].agg(["sum", "count"])
    ref = q[q["source"] == "orders_export"]
    gross = ref.loc[ref["kind"] == "gross", "amount"].sum()
    refunds = ref.loc[ref["kind"] == "refund", "amount"].sum()
    net_orders = gross + refunds
    cutoff = Q_END - pd.Timedelta(days=cutoff_days - 1)
    timing = ref.loc[ref["date"] >= cutoff, "amount"].sum()
    out = {"figures": {s: {"amount": float(v["sum"]), "rows": int(v["count"])} for s, v in figures.iterrows()},
           "refund_share": float(-refunds / gross), "timing_item": float(timing), "residual_pct": {}}
    for other, explained in (("finance_extract", 0.0), ("board_pack", -timing)):
        diff = figures.loc[other, "sum"] - net_orders
        out["residual_pct"][other] = float(abs(diff - explained) / net_orders * 100)
    out["passed"] = all(v <= TRUTH["residual_tolerance_pct"] for v in out["residual_pct"].values())
    return out


def check(result: dict) -> None:
    assert abs(result["refund_share"] - TRUTH["refund_share"]) <= 0.002, result
    assert result["timing_item"] > 0, result
    assert result["passed"], result
    assert all(v["rows"] > 0 for v in result["figures"].values()), result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``dimension`` is many:
#: source binds the placeholder, kind is named.
ROLES = {"dimension": "source", "timestamp": "date", "measure": "amount", "unit_id": "entry_id"}
SQL_PARAMS = {"cutoff_days": TRUTH["timing_cutoff_days"], "tolerance_pct": TRUTH["residual_tolerance_pct"]}


def _expect_items(out, ref) -> None:
    assert abs(float(out["refund_share"].iloc[0]) - ref["refund_share"]) <= 1e-9
    assert abs(float(out["timing_cutoff"].iloc[0]) - ref["timing_item"]) <= 0.01


def _expect_residual(out, ref) -> None:
    assert bool(out["ties_out"].all()) is ref["passed"]
    applied = dict(zip(out["source"], out["applied_item"]))
    assert applied == {"board_pack": "timing_cutoff", "finance_extract": "none"}, applied


def _expect_per_source(out, ref) -> None:
    for src, fig in ref["figures"].items():
        row = out[out["source"] == src]
        assert abs(float(row["amount"].iloc[0]) - fig["amount"]) <= 0.01 and int(row["rows"].iloc[0]) == fig["rows"]


SQL_EXPECT = {"reconciling_items": _expect_items, "residual": _expect_residual, "per_source": _expect_per_source}
