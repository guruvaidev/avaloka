"""Forty product lines over two full months of orders; five planted movers.

Three lines rise and two fall by amounts that fix their rank; two small-base lines
(eight orders) triple so the percentage guard has something to exclude; one line
appears only in October and one only in September.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"movers": ["P07", "P12", "P21", "P03", "P30"], "small_base_excluded": ["P38", "P39"],
         "new": ["P40"], "discontinued": ["P37"]}
#: line -> (September revenue, October revenue, September orders, October orders)
PLANTED = {"P07": (50_000, 70_000, 60, 70), "P12": (60_000, 78_000, 80, 90), "P21": (40_000, 26_000, 50, 40),
           "P03": (45_000, 56_250, 55, 60), "P30": (30_000, 21_600, 40, 35),
           "P38": (500, 2_000, 8, 8), "P39": (400, 1_600, 6, 9),
           "P37": (9_000, None, 30, 0), "P40": (None, 8_500, 0, 30)}


def _orders(r: np.random.Generator, line: str, month_start: str, total: float, n: int) -> list:
    dates = pd.date_range(month_start, periods=pd.Timestamp(month_start).days_in_month, freq="D")
    w = r.uniform(0.5, 1.5, n)
    amounts = np.round(total * w / w.sum(), 2)
    amounts[-1] += round(total - amounts.sum(), 2)
    picked = r.integers(0, len(dates), n)
    picked[0] = len(dates) - 1                            # the month's last day is always posted
    return [(f"{line}-{month_start[:7]}-{i}", line, dates[d], a) for i, (d, a) in enumerate(zip(picked, amounts))]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for i in range(1, 41):
        line = f"P{i:02d}"
        if line in PLANTED:
            s_rev, o_rev, s_n, o_n = PLANTED[line]
        else:
            s_rev = float(r.integers(5_000, 15_000))
            o_rev = round(s_rev * r.uniform(0.95, 1.05), 2)
            s_n = o_n = int(r.integers(25, 45))
        if s_rev is not None:
            rows += _orders(r, line, "2026-09-01", s_rev, s_n)
        if o_rev is not None:
            rows += _orders(r, line, "2026-10-01", o_rev, o_n)
    df = pd.DataFrame(rows, columns=["order_id", "product_line", "order_date", "revenue"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    d = df.assign(month=df["order_date"].dt.to_period("M"))
    months = sorted(d["month"].unique())[-2:]
    a, b = months
    last_posting = d.loc[d["month"] == b, "order_date"].max()
    complete = last_posting.day >= 25
    g = d[d["month"].isin(months)].groupby(["product_line", "month"])["revenue"].agg(["sum", "count"]).unstack()
    rev, cnt = g["sum"], g["count"]
    both = rev[[a, b]].notna().all(axis=1)
    change = (rev[b] - rev[a])[both]
    small = both & ((cnt[a] < 20) | (cnt[b] < 20))
    ranked = change.drop(index=small[small].index).sort_values(key=np.abs, ascending=False)
    total_change = float(rev[b].fillna(0).sum() - rev[a].fillna(0).sum())
    all_changes = float((rev[b].fillna(0) - rev[a].fillna(0)).sum())
    return {"months": [str(a), str(b)], "current_month_complete": bool(complete),
            "movers": list(ranked.index[:5]), "pct": {k: float(ranked[k] / rev[a][k]) for k in ranked.index[:5]},
            "small_base_excluded": sorted(small[small].index), "new": sorted(rev.index[rev[a].isna()]),
            "discontinued": sorted(rev.index[rev[b].isna()]), "tie_out": abs(all_changes - total_change) < 0.01}


def check(result: dict) -> None:
    assert result["current_month_complete"] and result["tie_out"], result
    assert result["movers"] == TRUTH["movers"], result
    assert result["small_base_excluded"] == TRUTH["small_base_excluded"], result
    assert result["new"] == TRUTH["new"] and result["discontinued"] == TRUTH["discontinued"], result
    ups = sum(1 for v in result["pct"].values() if v > 0)
    assert ups == 3, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "revenue", "timestamp": "order_date", "dimension": "product_line", "unit_id": "order_id"}
SQL_PARAMS: dict = {}


def _expect_rank(out, ref) -> None:
    movers = out[out["kind"] == "mover"]
    assert list(movers["line"].head(5)) == ref["movers"], list(movers["line"].head(5))
    assert list(out.loc[out["kind"] == "new", "line"]) == ref["new"]
    assert list(out.loc[out["kind"] == "discontinued", "line"]) == ref["discontinued"]
    assert movers.set_index("line").loc[ref["small_base_excluded"], "pct_change"].isna().all()


def _expect_completeness(out, ref) -> None:
    assert bool(out["incomplete"].iloc[-1]) is (not ref["current_month_complete"])


SQL_EXPECT = {"rank": _expect_rank, "completeness": _expect_completeness}
