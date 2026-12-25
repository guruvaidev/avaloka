"""A customer master and an orders fact with the join key unnamed, stacked in
one frame under a ``table`` column (the catalogue contract is one DataFrame).

``orders.customer_ref`` is contained in ``customers.id`` completely; a decoy
``orders.region_code`` shares about 60% of its values with ``customers.id`` by
construction (same integer range, different meaning). ``customers`` is not
unique on ``store_id`` or ``register_no`` alone but is on the pair.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_CUSTOMERS, N_ORDERS = 300, 1500
TRUTH = {"left_key": "customer_ref", "right_key": "id", "inclusion": 1.0,
         "decoy": "region_code", "decoy_inclusion_max": 0.7, "composite_key": ["store_id", "register_no"]}
INCLUSION_MIN, UNIQUE_MIN = 0.98, 0.99


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    ids = np.arange(5000, 5000 + N_CUSTOMERS)
    stores = r.integers(1, 7, N_CUSTOMERS)
    registers = np.zeros(N_CUSTOMERS, dtype=int)
    for s in np.unique(stores):                      # unique per (store, register)
        where = np.flatnonzero(stores == s)
        registers[where] = np.arange(1, len(where) + 1)
    customers = pd.DataFrame({"id": ids, "store_id": stores, "register_no": registers,
                              "name": [f"cust-{i}" for i in ids], "tier": r.choice(["gold", "silver"], N_CUSTOMERS)})
    # about 60% of decoy values land inside the id range; the rest just outside it
    decoy_pool = np.concatenate([r.choice(ids, 60, replace=False), np.arange(5300, 5340)])
    orders = pd.DataFrame({
        "order_id": np.arange(1, N_ORDERS + 1),
        "customer_ref": r.choice(ids, N_ORDERS),
        "region_code": r.choice(decoy_pool, N_ORDERS),
        "amount": np.round(r.gamma(2.0, 30.0, N_ORDERS), 2),
    })
    orders.loc[r.choice(N_ORDERS, 15, replace=False), "customer_ref"] = np.nan   # a null share to disclose
    return stack({"orders": orders, "customers": customers})


def stack(tables: dict[str, pd.DataFrame]) -> pd.DataFrame:
    """Two tables as one frame: a ``table`` column and the union of columns."""
    return pd.concat([t.assign(table=name) for name, t in tables.items()], ignore_index=True)


def unstack(df: pd.DataFrame) -> dict[str, pd.DataFrame]:
    return {name: part.drop(columns="table").dropna(axis=1, how="all").reset_index(drop=True)
            for name, part in df.groupby("table", sort=False)}


def _as_text(s: pd.Series) -> pd.Series:
    s = s.dropna()
    if pd.api.types.is_float_dtype(s) and (s == s.round()).all():
        s = s.astype("int64")
    return s.astype(str).str.strip()


def reference(df: pd.DataFrame) -> dict:
    tables = unstack(df)
    left, right = tables["orders"], tables["customers"]
    uniq = {c: _as_text(right[c]).nunique() / max(1, _as_text(right[c]).size) for c in right.columns}
    pairs = []
    for lc in left.columns:
        lv = set(_as_text(left[lc]))
        if not lv or left[lc].dtype.kind == "f" and not (left[lc].dropna() == left[lc].dropna().round()).all():
            continue
        for rc in right.columns:
            rv = set(_as_text(right[rc]))
            inc = len(lv & rv) / len(lv)
            if inc > 0.5:
                pairs.append({"left": lc, "right": rc, "inclusion": round(inc, 4), "right_unique": round(uniq[rc], 4),
                              "shared_tokens": len(set(lc.split("_")) & set(rc.split("_")))})
    accepted = [p for p in pairs if p["inclusion"] >= INCLUSION_MIN and p["right_unique"] >= UNIQUE_MIN]
    accepted.sort(key=lambda p: (-p["inclusion"], -p["shared_tokens"]))
    rejected = [p for p in pairs if p not in accepted]
    composites = []
    for a, b in [(a, b) for i, a in enumerate(right.columns) for b in list(right.columns)[i + 1:]]:
        if uniq[a] < UNIQUE_MIN and uniq[b] < UNIQUE_MIN and not right[[a, b]].duplicated().any():
            composites.append([a, b])
    return {"best": accepted[0] if accepted else None, "accepted": accepted, "rejected": rejected,
            "composite_keys": composites, "left_null_share": float(left[accepted[0]["left"]].isna().mean()) if accepted else None}


def check(result: dict) -> None:
    best = result["best"]
    assert best and best["left"] == TRUTH["left_key"] and best["right"] == TRUTH["right_key"], result
    assert best["inclusion"] == TRUTH["inclusion"], best
    decoys = [p for p in result["rejected"] if p["left"] == TRUTH["decoy"]]
    assert decoys and all(p["inclusion"] <= TRUTH["decoy_inclusion_max"] for p in decoys), decoys
    assert not any(p["left"] == TRUTH["decoy"] for p in result["accepted"]), result["accepted"]
    assert TRUTH["composite_key"] in result["composite_keys"], result["composite_keys"]
    assert 0 < result["left_null_share"] < 0.02, result["left_null_share"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun). Both tables are
#: stacked under ``table``; the right-side id is the literal ``id`` column the Method names.
ROLES = {"key": "customer_ref", "measure": "amount"}
SQL_PARAMS: dict = {}


def _expect_inclusion(out, ref) -> None:
    assert float(out["inclusion_left_in_right"].iloc[0]) == ref["best"]["inclusion"] == 1.0


SQL_EXPECT = {"inclusion": _expect_inclusion}
