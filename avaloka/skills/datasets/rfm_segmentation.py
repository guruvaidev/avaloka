"""Order lines for 800 customers drawn from four planted RFM archetypes.

Recency, frequency and order value are disjoint across the archetypes, so the
rank quintiles fall exactly on the archetype boundaries and the rule-based
segments must recover the planted sizes. Refund lines (negative amounts) are
planted so monetary has to be netted and frequency counts purchases only.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
AS_OF = pd.Timestamp("2026-06-30")
TRUTH = {"segment_sizes": {"champions": 160, "loyal": 320, "at_risk": 160, "lost": 160},
         "highest_monetary_segment": "champions"}
#: archetype: (count, recency days lo/hi, orders lo/hi, order value mean)
ARCHETYPES = {
    "champions": (160, 1, 30, 12, 20, 95.0),
    "loyal": (320, 31, 180, 2, 7, 60.0),
    "at_risk": (160, 181, 365, 8, 11, 55.0),
    "lost": (160, 366, 700, 1, 1, 30.0),
}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows, cid = [], 1
    for lo_r, hi_r, lo_f, hi_f, value, n in ((a[1], a[2], a[3], a[4], a[5], a[0]) for a in ARCHETYPES.values()):
        for _ in range(n):
            n_orders = int(r.integers(lo_f, hi_f + 1))
            last = int(r.integers(lo_r, hi_r + 1))
            # earlier orders spread over the two years before the last one
            gaps = np.sort(r.integers(0, 600, n_orders - 1)) if n_orders > 1 else np.array([], dtype=int)
            offsets = np.concatenate([[last], last + 1 + gaps])
            for k, off in enumerate(offsets):
                amount = round(float(r.lognormal(np.log(value), 0.25)), 2)
                rows.append((cid, f"O{cid:04d}-{k}", AS_OF - pd.Timedelta(days=int(off)), amount))
                if r.random() < 0.06:                     # a partial refund, booked five days later
                    rows.append((cid, f"R{cid:04d}-{k}", AS_OF - pd.Timedelta(days=int(off)) + pd.Timedelta(days=5),
                                 -round(amount * 0.5, 2)))
            cid += 1
    df = pd.DataFrame(rows, columns=["customer_id", "order_id", "order_date", "amount"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def _score(series: pd.Series, ascending: bool) -> pd.Series:
    """Quintile 1..5 by rank, ties broken by order, 5 = best."""
    ranks = series.rank(method="first", ascending=ascending)
    return pd.qcut(ranks, 5, labels=[1, 2, 3, 4, 5]).astype(int)


def reference(df: pd.DataFrame, as_of: pd.Timestamp = AS_OF) -> dict:
    purchases = df[df["amount"] > 0]
    per = purchases.groupby("customer_id").agg(last=("order_date", "max"), frequency=("order_id", "nunique"))
    per["recency_days"] = (as_of - per["last"]).dt.days
    per["monetary"] = df.groupby("customer_id")["amount"].sum()      # refunds netted
    per["R"] = _score(per["recency_days"], ascending=False)           # fewer days = higher score
    per["F"] = _score(per["frequency"], ascending=True)
    per["M"] = _score(per["monetary"], ascending=True)
    seg = pd.Series("other", index=per.index)
    seg[(per["R"] == 5) & (per["F"] >= 4)] = "champions"
    seg[(per["R"] <= 2) & (per["F"] >= 4)] = "at_risk"
    seg[(per["R"] <= 2) & (per["F"] <= 3)] = "lost"
    seg[(per["R"].between(3, 4)) & (per["F"] >= 2) & (seg == "other")] = "loyal"
    per["segment"] = seg
    sizes = per["segment"].value_counts().to_dict()
    monetary = per.groupby("segment")["monetary"].mean()
    return {"segment_sizes": {k: int(v) for k, v in sizes.items()}, "as_of": str(as_of.date()),
            "highest_monetary_segment": str(monetary.idxmax()), "mean_monetary": monetary.round(2).to_dict()}


def check(result: dict) -> None:
    for seg, n in TRUTH["segment_sizes"].items():
        got = result["segment_sizes"].get(seg, 0)
        assert abs(got - n) <= 0.10 * n, (seg, got, n, result)
    assert result["highest_monetary_segment"] == TRUTH["highest_monetary_segment"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "customer_id", "timestamp": "order_date", "measure": "amount", "key": "order_id"}
SQL_PARAMS: dict = {}


def _expect_per_customer(out, ref) -> None:
    assert len(out) == sum(ref["segment_sizes"].values())
    assert (out["frequency"] >= 1).all()


SQL_EXPECT = {"per_customer": _expect_per_customer}
