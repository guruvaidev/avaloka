"""Four behavioural segments of 400 customers each, one monetary feature skewed.

The segments differ in order rate, basket size, recency and discount share; basket
size is log-normal so the log-transform guard matters. The planted label is kept so
the recovered clustering can be scored against it.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from sklearn.cluster import KMeans
from sklearn.metrics import adjusted_rand_score, silhouette_score
from sklearn.preprocessing import StandardScaler

from ._common import as_dataset, rng

SEED = 20261129
PER_SEGMENT = 400
CENTRES = {  # orders_per_month, log basket, days_since_last, discount_share
    0: (6.0, 3.0, 5.0, 0.05), 1: (1.0, 4.5, 60.0, 0.02), 2: (3.0, 2.5, 20.0, 0.40), 3: (0.5, 3.5, 150.0, 0.15),
}
TRUTH = {"k": 4, "min_ari": 0.9, "segment_sizes": [400, 400, 400, 400]}
FEATURES = ["orders_per_month", "avg_basket", "days_since_last", "discount_share"]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    parts = []
    for seg, (o, lb, d, s) in CENTRES.items():
        parts.append(pd.DataFrame({
            "customer_id": np.arange(seg * PER_SEGMENT, (seg + 1) * PER_SEGMENT) + 1,
            "orders_per_month": np.clip(r.normal(o, 0.35, PER_SEGMENT), 0.05, None).round(3),
            "avg_basket": np.exp(r.normal(lb, 0.25, PER_SEGMENT)).round(2),
            "days_since_last": np.clip(r.normal(d, 6, PER_SEGMENT), 0, None).round(1),
            "discount_share": np.clip(r.normal(s, 0.03, PER_SEGMENT), 0, 1).round(4),
            "planted_segment": seg,
        }))
    return pd.concat(parts).sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    X = df[FEATURES].copy()
    X["avg_basket"] = np.log1p(X["avg_basket"])
    Z = StandardScaler().fit_transform(X)
    scores = {}
    for k in range(2, 9):
        labels = KMeans(n_clusters=k, n_init=5, random_state=SEED).fit_predict(Z)
        scores[k] = float(silhouette_score(Z, labels, sample_size=1000, random_state=SEED))
    k = max(scores, key=scores.get)
    a = KMeans(n_clusters=k, n_init=5, random_state=SEED).fit_predict(Z)
    b = KMeans(n_clusters=k, n_init=5, random_state=SEED + 1).fit_predict(Z)
    sizes = sorted(pd.Series(a).value_counts().tolist())
    return {"k": int(k), "silhouette_by_k": scores, "stability_ari": float(adjusted_rand_score(a, b)),
            "ari_vs_planted": float(adjusted_rand_score(df["planted_segment"], a)), "segment_sizes": sizes,
            "traits": df.assign(cluster=a).groupby("cluster")[FEATURES].median().round(2).to_dict("index")}


def check(result: dict) -> None:
    assert result["k"] == TRUTH["k"], result["silhouette_by_k"]
    assert result["ari_vs_planted"] >= TRUTH["min_ari"] and result["stability_ari"] >= 0.9, result
    assert result["segment_sizes"] == TRUTH["segment_sizes"], result["segment_sizes"]


dataset = as_dataset(generate, TRUTH)

#: role -> column; ``dimension`` is the planted segment, standing in for the k-means label the plan produces.
ROLES = {"unit_id": "customer_id", "measure": "avg_basket", "dimension": "planted_segment"}
SQL_PARAMS: dict = {}


def _expect_traits(out, ref) -> None:
    assert sorted(out["members"].tolist()) == sorted(TRUTH["segment_sizes"])


SQL_EXPECT = {"traits": _expect_traits}
