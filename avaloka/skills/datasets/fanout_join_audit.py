"""A fact table of order lines and a product lookup with five keys duplicated
(two of them three times), stacked under a ``table`` column.

The duplicated keys are the best sellers, so the join fans out about 1.4 × and
inflates the revenue sum by the same factor.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_PRODUCTS, N_LINES = 40, 1600
TRUTH = {"duplicated_keys": 5, "max_multiplicity": 3, "fanout_factor_min": 1.35, "fanout_factor_max": 1.45,
         "unmatched_fact_rows": 0}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    products = pd.DataFrame({"product_id": np.arange(100, 100 + N_PRODUCTS),
                             "category": r.choice(["tools", "garden", "kitchen", "toys"], N_PRODUCTS),
                             "list_price": np.round(r.uniform(5, 80, N_PRODUCTS), 2)})
    hot = np.arange(100, 105)                                         # the five best sellers
    weights = np.where(np.isin(products["product_id"], hot), 2.8, 1.0)   # hot share ≈ 0.29 → fan-out ≈ 1.4
    lines = pd.DataFrame({"line_id": np.arange(1, N_LINES + 1),
                          "product_id": r.choice(products["product_id"], N_LINES, p=weights / weights.sum()),
                          "quantity": r.integers(1, 4, N_LINES)})
    lines["revenue"] = np.round(lines["quantity"] * lines["product_id"].map(products.set_index("product_id")["list_price"]), 2)
    dupes = products[products["product_id"].isin(hot)].copy()
    dupes["category"] = "promo"                                       # a second description per hot product
    triple = dupes[dupes["product_id"].isin(hot[:2])].assign(category="clearance")
    products = pd.concat([products, dupes, triple], ignore_index=True)
    return pd.concat([lines.assign(table="order_lines"), products.assign(table="products")], ignore_index=True)


def reference(df: pd.DataFrame) -> dict:
    parts = {n: p.drop(columns="table").dropna(axis=1, how="all") for n, p in df.groupby("table", sort=False)}
    fact, dim = parts["order_lines"], parts["products"]
    mult = dim.groupby("product_id").size()
    dup_keys = mult[mult > 1]
    joined = fact.merge(dim, on="product_id", how="left")
    inner = fact.merge(dim[["product_id"]].drop_duplicates(), on="product_id", how="inner")
    before, after = float(fact["revenue"].sum()), float(joined["revenue"].sum())
    per_key = fact.groupby("product_id")["revenue"].sum()
    double_counted = float(sum(per_key.get(k, 0.0) * (m - 1) for k, m in dup_keys.items()))
    return {"double_counted": round(double_counted, 2),"duplicated_keys": int(len(dup_keys)), "max_multiplicity": int(mult.max()),
            "duplicated_key_list": [int(k) for k in dup_keys.index],
            "fanout_factor": round(len(joined) / len(fact), 4), "revenue_before": before, "revenue_after": after,
            "inflation_factor": round(after / before, 4), "unmatched_fact_rows": int(len(fact) - len(inner)),
            "sums_refused": bool(len(joined) > len(fact))}


def check(result: dict) -> None:
    assert result["duplicated_keys"] == TRUTH["duplicated_keys"], result
    assert result["max_multiplicity"] == TRUTH["max_multiplicity"], result
    assert TRUTH["fanout_factor_min"] <= result["fanout_factor"] <= TRUTH["fanout_factor_max"], result["fanout_factor"]
    # the inflation is exactly the duplicated keys' revenue counted (multiplicity − 1) extra times
    assert abs(result["revenue_after"] - result["revenue_before"] - result["double_counted"]) < 0.01, result
    assert result["inflation_factor"] > 1.2, result["inflation_factor"]
    assert result["unmatched_fact_rows"] == TRUTH["unmatched_fact_rows"] and result["sums_refused"], result
    assert sorted(result["duplicated_key_list"]) == [100, 101, 102, 103, 104], result["duplicated_key_list"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"key": "product_id", "measure": "revenue", "dimension": "category"}
SQL_PARAMS: dict = {}


def _expect_multiplicity(out, ref) -> None:
    assert len(out) == ref["duplicated_keys"] and int(out["n"].max()) == ref["max_multiplicity"]


def _expect_fanout(out, ref) -> None:
    assert abs(float(out["fanout"].iloc[0]) - ref["fanout_factor"]) < 1e-4


SQL_EXPECT = {"multiplicity": _expect_multiplicity, "fanout": _expect_fanout}
