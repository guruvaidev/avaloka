"""Customer-month subscription rows for 24 months with a churn spike in month 18.

Twenty new logos arrive each month against 10,000 of acquisition spend (CAC 500);
monthly churn is 2 percent except month 18, where it is 15 percent. A fifth of
customers are billed annually (amount × 12 in the row), and a few trial rows carry
zero MRR. The bridge reconciles by construction because the rows are the ledger.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, months, rng

SEED = 20261129
TRUTH = {"churn_spike_month": 18, "cac": 500.0, "bridge_max_residual": 0.0}
N_MONTHS, NEW_PER_MONTH, SPEND = 24, 20, 10_000.0
PLANS = {"basic": 50.0, "team": 120.0, "business": 300.0}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    idx = months("2025-01-01", N_MONTHS)
    active: dict[str, tuple[str, str]] = {}          # customer -> (plan, interval)
    rows, next_id = [], 1
    for m in range(1, N_MONTHS + 1):
        churn_p = 0.15 if m == TRUTH["churn_spike_month"] else 0.02
        for cid in list(active):
            if r.random() < churn_p:
                del active[cid]
            elif r.random() < 0.04:                   # plan change, up or down
                plan, interval = active[cid]
                active[cid] = (list(PLANS)[(list(PLANS).index(plan) + r.choice([-1, 1])) % 3], interval)
        for _ in range(NEW_PER_MONTH):
            active[f"C{next_id:04d}"] = (str(r.choice(list(PLANS))), "annual" if r.random() < 0.2 else "monthly")
            next_id += 1
        for cid, (plan, interval) in active.items():
            price = PLANS[plan]
            rows.append((cid, idx[m - 1], plan, interval, price * 12 if interval == "annual" else price, False, SPEND))
        for k in range(3):                            # trial rows: no MRR
            rows.append((f"T{m:02d}{k}", idx[m - 1], "trial", "monthly", 0.0, True, SPEND))
    return pd.DataFrame(rows, columns=["customer_id", "month", "plan", "billing_period", "amount_billed", "is_trial",
                                       "marketing_spend"])


def reference(df: pd.DataFrame) -> dict:
    d = df[~df["is_trial"]].copy()
    divisor = d["billing_period"].map({"monthly": 1, "quarterly": 3, "annual": 12})
    assert divisor.notna().all(), "unknown billing interval"
    d["mrr"] = d["amount_billed"] / divisor
    wide = d.pivot_table(index="customer_id", columns="month", values="mrr", aggfunc="sum").fillna(0.0)
    cols = list(wide.columns)
    out = []
    for i, m in enumerate(cols):
        cur = wide[m]
        prev = wide[cols[i - 1]] if i else pd.Series(0.0, index=wide.index)
        new = cur[(prev == 0) & (cur > 0)].sum()
        churned = prev[(prev > 0) & (cur == 0)].sum()
        both = (prev > 0) & (cur > 0)
        expansion = (cur - prev)[both & (cur > prev)].sum()
        contraction = (prev - cur)[both & (cur < prev)].sum()
        opening = int((prev > 0).sum())
        churn_logos = int(((prev > 0) & (cur == 0)).sum())
        spend = float(df.loc[df["month"] == m, "marketing_spend"].iloc[0])
        new_logos = int(((prev == 0) & (cur > 0)).sum())
        out.append({"month": i + 1, "mrr": float(cur.sum()), "new": float(new), "expansion": float(expansion),
                    "contraction": float(contraction), "churned": float(churned),
                    "residual": float(cur.sum() - prev.sum() - (new + expansion - contraction - churned)),
                    "opening_logos": opening, "logo_churn_rate": churn_logos / opening if opening else float("nan"),
                    "cac": spend / new_logos if new_logos else float("nan")})
    t = pd.DataFrame(out)
    eligible = t[t["opening_logos"] >= 50]
    typical = float(eligible["logo_churn_rate"].median())
    # a spike is a churn count that is improbable under the typical rate for that month's base
    spikes = [int(row["month"]) for _, row in eligible.iterrows()
              if stats.binomtest(int(round(row["logo_churn_rate"] * row["opening_logos"])), int(row["opening_logos"]),
                                 typical, alternative="greater").pvalue < 0.001]
    return {"bridge_max_residual": float(t["residual"].abs().max()), "spike_months": [int(m) for m in spikes],
            "cac_latest": float(t["cac"].iloc[-1]), "trials_excluded": int(df["is_trial"].sum()),
            "mrr_latest": float(t["mrr"].iloc[-1])}


def check(result: dict) -> None:
    assert result["bridge_max_residual"] <= 1e-6, result
    assert result["spike_months"] == [TRUTH["churn_spike_month"]], result
    assert abs(result["cac_latest"] - TRUTH["cac"]) <= 1e-6, result
    assert result["trials_excluded"] > 0, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``measure`` is many:
#: amount_billed binds the placeholder, marketing_spend is named as the acquisition spend.
ROLES = {"unit_id": "customer_id", "timestamp": "month", "measure": "amount_billed", "dimension": "plan"}
SQL_PARAMS: dict = {}


def _expect_reconcile(out, ref) -> None:
    assert float(out["residual"].abs().max()) <= 1e-6 + ref["bridge_max_residual"]
    assert abs(float(out["mrr"].iloc[-1]) - ref["mrr_latest"]) <= 0.01


def _expect_bridge(out, ref) -> None:
    idx = out["month"].rank(method="dense").astype(int)
    rate = (out["churned_logos"] / out["opening_logos"].replace(0, float("nan"))).set_axis(idx)
    assert int(rate.idxmax()) == ref["spike_months"][0], rate.sort_values().tail(3)


def _expect_cac(out, ref) -> None:
    assert abs(float(out["cac"].iloc[-1]) - ref["cac_latest"]) <= 1e-6


SQL_EXPECT = {"reconcile": _expect_reconcile, "bridge": _expect_bridge, "cac": _expect_cac}
