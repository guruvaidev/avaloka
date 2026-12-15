"""Orders for fifteen products; two have a planted high 60-day repeat rate.

Each product's first-time buyers repeat within 60 days with probability 0.20,
except ``P02`` and ``P07`` at 0.45. Two products have too few first buyers to
rank, and some first purchases fall inside the last 60 days of the data so
they cannot have had the chance to repeat and must be excluded.
"""

from __future__ import annotations

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
DATA_START, DATA_END = pd.Timestamp("2025-01-01"), pd.Timestamp("2025-12-31")
WINDOW_DAYS, MIN_FIRST_BUYERS = 60, 50
PRODUCTS = [f"P{i:02d}" for i in range(1, 16)]
HIGH = ["P02", "P07"]
SMALL = ["P13", "P15"]
TRUTH = {"top_products": HIGH, "repeat_rate_top": 0.45, "repeat_rate_base": 0.2, "excluded_products": 2}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows, cid = [], 1
    span = (DATA_END - DATA_START).days
    for p in PRODUCTS:
        n = 30 if p in SMALL else (300 if p in HIGH else 150)
        rate = TRUTH["repeat_rate_top"] if p in HIGH else TRUTH["repeat_rate_base"]
        for _ in range(n):
            first = DATA_START + pd.Timedelta(days=int(r.integers(0, span + 1)))
            rows.append((cid, p, first, round(float(r.gamma(3, 12)), 2)))
            if r.random() < rate:
                again = first + pd.Timedelta(days=int(r.integers(1, WINDOW_DAYS + 1)))
                if again <= DATA_END:
                    rows.append((cid, p, again, round(float(r.gamma(3, 12)), 2)))
            if r.random() < 0.1:                                   # a late repeat, outside the window
                late = first + pd.Timedelta(days=int(r.integers(WINDOW_DAYS + 1, 200)))
                if late <= DATA_END:
                    rows.append((cid, p, late, round(float(r.gamma(3, 12)), 2)))
            cid += 1
    df = pd.DataFrame(rows, columns=["customer_id", "product_id", "order_date", "amount"])
    return df.sort_values(["order_date", "customer_id"]).reset_index(drop=True)


def reference(df: pd.DataFrame, data_end: pd.Timestamp = DATA_END, window: int = WINDOW_DAYS,
              min_n: int = MIN_FIRST_BUYERS) -> dict:
    from statsmodels.stats.proportion import proportion_confint

    first = df.groupby(["customer_id", "product_id"])["order_date"].min().rename("first").reset_index()
    first = first[first["first"] <= data_end - pd.Timedelta(days=window)]       # right-censoring
    d = df.merge(first, on=["customer_id", "product_id"])
    d["repeat"] = (d["order_date"] > d["first"]) & (d["order_date"] <= d["first"] + pd.Timedelta(days=window))
    per = d.groupby(["customer_id", "product_id"])["repeat"].any().reset_index()
    agg = per.groupby("product_id")["repeat"].agg(first_buyers="size", repeaters="sum")
    excluded = agg[agg["first_buyers"] < min_n]
    agg = agg[agg["first_buyers"] >= min_n].copy()
    agg["rate"] = agg["repeaters"] / agg["first_buyers"]
    lo, hi = proportion_confint(agg["repeaters"], agg["first_buyers"], alpha=0.05, method="wilson")
    agg["wilson_low"], agg["wilson_high"] = lo, hi
    agg = agg.sort_values("wilson_low", ascending=False)
    return {"ranking": agg.round(4).reset_index().to_dict("records"), "excluded_products": int(len(excluded)),
            "top_products": list(agg.index[:2])}


def check(result: dict) -> None:
    assert sorted(result["top_products"]) == sorted(TRUTH["top_products"]), result["top_products"]
    assert result["excluded_products"] == TRUTH["excluded_products"], result["excluded_products"]
    rates = {r["product_id"]: r["rate"] for r in result["ranking"]}
    for p, rate in rates.items():
        want = TRUTH["repeat_rate_top"] if p in TRUTH["top_products"] else TRUTH["repeat_rate_base"]
        assert abs(rate - want) <= 0.08, (p, rate, want)


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "customer_id", "dimension": "product_id", "timestamp": "order_date", "measure": "amount"}
SQL_PARAMS: dict = {}


def _expect_repeat_flag(out, ref) -> None:
    assert set(out["product_id"].head(2)) == set(ref["top_products"]), out.head(3)
    assert len(out) == len(ref["ranking"])                     # the same products survive the 50-buyer floor
    by = {r["product_id"]: r for r in ref["ranking"]}
    for _, row in out.iterrows():
        assert int(row["first_buyers"]) == by[row["product_id"]]["first_buyers"], row.to_dict()


SQL_EXPECT = {"repeat_flag": _expect_repeat_flag}
