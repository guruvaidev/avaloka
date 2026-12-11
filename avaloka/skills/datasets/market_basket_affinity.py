"""Two thousand baskets in long form with three planted item pairs and a decoy.

A planted pair is bought together far more often than its items' popularity
would predict (lift well above 3). ``bananas`` is in most baskets, so it
co-occurs with everything at high confidence but a lift near 1: the skill
must rank by lift, not by confidence.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_BASKETS = 2000
PAIRS = [["pasta", "pasta_sauce"], ["chips", "salsa"], ["razor", "shaving_foam"]]
DECOY = "bananas"
FILLER = ["milk", "bread", "eggs", "apples", "cheese", "coffee", "tea", "rice", "yogurt", "butter",
          "onions", "tomatoes", "chicken", "beef", "cereal", "juice", "soap", "shampoo"]
TRUTH = {"planted_pairs": PAIRS, "decoy_item": DECOY, "min_lift": 3.0}
MIN_SUPPORT, MIN_LIFT = 0.01, 1.2


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for b in range(1, N_BASKETS + 1):
        items = set(np.array(FILLER)[r.random(len(FILLER)) < 0.12])
        for a, c in PAIRS:
            if r.random() < 0.08:
                items |= {a, c}
            else:
                items |= {x for x in (a, c) if r.random() < 0.03}
        if r.random() < 0.6:
            items.add(DECOY)
        if not items:
            items.add(FILLER[int(r.integers(len(FILLER)))])
        rows += [(b, it) for it in sorted(items)]
    return pd.DataFrame(rows, columns=["basket_id", "item"])


def reference(df: pd.DataFrame, min_support: float = MIN_SUPPORT, min_lift: float = MIN_LIFT) -> dict:
    d = df.drop_duplicates(["basket_id", "item"])
    n = d["basket_id"].nunique()
    item_support = d.groupby("item")["basket_id"].nunique() / n
    pairs = d.merge(d, on="basket_id")
    pairs = pairs[pairs["item_x"] < pairs["item_y"]]
    sup = pairs.groupby(["item_x", "item_y"])["basket_id"].nunique() / n
    rules = sup[sup >= min_support].rename("support").reset_index()
    rules["lift"] = rules["support"] / (rules["item_x"].map(item_support) * rules["item_y"].map(item_support))
    rules["confidence_x_to_y"] = rules["support"] / rules["item_x"].map(item_support)
    rules["confidence_y_to_x"] = rules["support"] / rules["item_y"].map(item_support)
    rules = rules[rules["lift"] > min_lift].sort_values("lift", ascending=False).reset_index(drop=True)
    return {"baskets": int(n), "rules": rules.round(4).to_dict("records"),
            "top_pairs": [sorted([a, b]) for a, b in rules[["item_x", "item_y"]].head(3).itertuples(index=False)]}


def check(result: dict) -> None:
    assert sorted(result["top_pairs"]) == sorted(sorted(p) for p in TRUTH["planted_pairs"]), result["top_pairs"]
    assert all(r["lift"] >= TRUTH["min_lift"] for r in result["rules"][:3]), result["rules"][:3]
    assert not any(TRUTH["decoy_item"] in (r["item_x"], r["item_y"]) for r in result["rules"]), "decoy survived"


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"key": "basket_id", "dimension": "item"}
SQL_PARAMS: dict = {}


def _expect_pair_support(out, ref) -> None:
    top = [sorted([a, b]) for a, b in zip(out["item_a"].head(3), out["item_b"].head(3))]
    assert top == [sorted(p) for p in ref["top_pairs"]], top
    assert (out["lift"] > 1.2).all()


SQL_EXPECT = {"pair_support": _expect_pair_support}
