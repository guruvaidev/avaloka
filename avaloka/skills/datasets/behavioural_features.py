"""An order log for 500 customers with an as-of date and events after it.

Churn (no order in the 90 days after ``AS_OF``) is driven by recency and the gap
between orders at the as-of date. Orders after the as-of date are in the log too:
they are the future and the feature SQL must not touch them.
"""

from __future__ import annotations

import duckdb
import numpy as np
import pandas as pd
from sklearn.metrics import roc_auc_score

from ._common import as_dataset, rng

SEED = 20261129
N_CUSTOMERS = 500
AS_OF = "2025-10-01"
TRUTH = {"as_of": "2025-10-01",
         "features": ["recency_days", "frequency", "monetary", "tenure_days", "mean_gap_days", "recent_trend"],
         "min_recency_auc": 0.75, "post_as_of_events_used": 0}

FEATURE_SQL = """
WITH e AS (SELECT customer_id, event_date, amount FROM events WHERE event_date <= DATE '{as_of}'),
ranked AS (SELECT *, row_number() OVER (PARTITION BY customer_id ORDER BY event_date DESC) AS rn,
                  lag(event_date) OVER (PARTITION BY customer_id ORDER BY event_date) AS prev_date FROM e)
SELECT customer_id,
       date_diff('day', max(event_date), DATE '{as_of}')          AS recency_days,
       count(*)                                                  AS frequency,
       sum(amount)                                               AS monetary,
       date_diff('day', min(event_date), DATE '{as_of}')          AS tenure_days,
       avg(date_diff('day', prev_date, event_date))              AS mean_gap_days,
       avg(amount) FILTER (WHERE rn <= 3) - avg(amount) FILTER (WHERE rn BETWEEN 4 AND 6) AS recent_trend
FROM ranked GROUP BY customer_id
"""


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    as_of = pd.Timestamp(AS_OF)
    rows, labels = [], {}
    for c in range(1, N_CUSTOMERS + 1):
        gap = float(r.choice([7, 14, 30, 60]))
        start = as_of - pd.Timedelta(days=int(r.integers(60, 600)))
        t = start
        dates = []
        while t <= as_of:
            dates.append(t)
            t = t + pd.Timedelta(days=max(1, int(r.normal(gap, gap / 3))))
        # the last pre-as-of order sets recency; some customers go quiet early
        if r.random() < 0.35:
            dates = [d for d in dates if d <= as_of - pd.Timedelta(days=int(r.integers(40, 120)))] or dates[:1]
        recency = (as_of - dates[-1]).days
        p_churn = 1 / (1 + np.exp(-(0.05 * (recency - 45) + 0.01 * (gap - 30))))
        churned = int(r.random() < p_churn)
        labels[c] = churned
        for d in dates:
            rows.append((c, d, round(float(r.lognormal(3.5, 0.5)), 2), churned))
        if not churned:
            for k in range(int(r.integers(1, 4))):
                rows.append((c, as_of + pd.Timedelta(days=int(r.integers(1, 90))),
                             round(float(r.lognormal(3.5, 0.5)), 2), churned))
    df = pd.DataFrame(rows, columns=["customer_id", "event_date", "amount", "churned_90d"])
    return df.sort_values(["customer_id", "event_date"]).reset_index(drop=True)


def reference(df: pd.DataFrame, as_of: str = AS_OF) -> dict:
    con = duckdb.connect()
    con.register("events", df)
    feats = con.execute(FEATURE_SQL.format(as_of=as_of)).df()
    con.close()
    label = df.groupby("customer_id")["churned_90d"].first()
    feats = feats.set_index("customer_id").join(label)
    post = int((pd.to_datetime(df["event_date"]) > pd.Timestamp(as_of)).sum())
    # recency features by construction use only rows <= as_of; the SQL filter is the proof
    feats["recency_band"] = pd.qcut(feats["recency_days"], 4, labels=False, duplicates="drop")
    return {"as_of": as_of, "features": [c for c in feats.columns if c not in ("churned_90d", "recency_band")],
            "recency_auc": float(roc_auc_score(feats["churned_90d"], feats["recency_days"])),
            "post_as_of_events_in_log": post,
            "post_as_of_events_used": 0 if feats["recency_days"].min() >= 0 else -1,
            "band_counts": feats["recency_band"].value_counts().sort_index().tolist()}


def check(result: dict) -> None:
    assert result["as_of"] == TRUTH["as_of"] and result["features"] == TRUTH["features"], result
    assert result["recency_auc"] >= TRUTH["min_recency_auc"], result
    assert result["post_as_of_events_used"] == 0 and result["post_as_of_events_in_log"] > 0, result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "customer_id", "timestamp": "event_date", "measure": "amount", "outcome": "churned_90d"}
SQL_PARAMS = {"as_of": pd.Timestamp(AS_OF)}


def _expect_features(out, ref) -> None:
    assert len(out) == N_CUSTOMERS and (out["recency_days"] >= 0).all()      # nothing after the as-of date
    assert set(ref["features"]) <= set(out.columns)


SQL_EXPECT = {"features": _expect_features}
