"""Twenty-five suppliers, ~60 deliveries each; three planted high-risk suppliers.

S07 is late often, S14 has a wide lead-time tail and many rejects, S22 is both late
and defect-prone; S19 is the only supplier of its category (concentration 1.0) with
an average record. S25 has only 12 closed deliveries so the minimum-history guard
has a case, and 5% of orders are open (no delivery date).
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.stats.proportion import proportion_confint

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"high_risk": ["S07", "S14", "S22"], "single_source": "S19"}
WEIGHTS = {"on_time": 0.35, "lead_time_spread": 0.25, "defects": 0.25, "concentration": 0.15}
MIN_DELIVERIES = 20
PROFILE = {  # supplier: (p_on_time, lead-time sigma, defect rate)
    "S07": (0.55, 0.3, 0.02), "S14": (0.85, 0.9, 0.08), "S22": (0.60, 0.5, 0.07),
}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    categories = ["packaging", "electronics", "metal", "chemicals", "specialty_glass"]
    for i in range(1, 26):
        sid = f"S{i:02d}"
        n = 12 if sid == "S25" else int(r.integers(50, 70))
        p_on, sigma, p_def = PROFILE.get(sid, (0.92, 0.25, 0.01))
        category = "specialty_glass" if sid == "S19" else categories[(i - 1) % 4]
        for j in range(n):
            order = pd.Timestamp("2026-01-05") + pd.Timedelta(days=int(r.integers(0, 300)))
            promised = order + pd.Timedelta(days=14)
            lead = max(2.0, float(r.lognormal(np.log(13), sigma)))
            delivered = order + pd.Timedelta(days=round(lead))
            on_time = int(delivered <= promised) if r.uniform() < p_on else int(delivered <= promised and r.uniform() < 0.5)
            if not on_time and delivered <= promised:
                delivered = promised + pd.Timedelta(days=int(r.integers(1, 6)))
            open_order = r.uniform() < 0.05
            qty = int(r.integers(100, 2000))
            rows.append((f"PO{i:02d}{j:03d}", sid, category, order, promised, pd.NaT if open_order else delivered,
                         qty, int(r.binomial(qty, p_def)), round(float(r.uniform(2_000, 40_000)), 2)))
    df = pd.DataFrame(rows, columns=["po_number", "supplier", "category", "order_date", "promised_date",
                                     "delivered_date", "qty", "qty_rejected", "spend"])
    # the on-time flag the skill binds as its outcome (derived, no draw); open orders carry no flag
    df["on_time"] = (df["delivered_date"] <= df["promised_date"]).where(df["delivered_date"].notna())
    return df


def _scale(s: pd.Series) -> pd.Series:
    lo, hi = s.min(), s.max()
    return (s - lo) / (hi - lo) if hi > lo else s * 0


def reference(df: pd.DataFrame) -> dict:
    closed = df.dropna(subset=["delivered_date"]).copy()
    open_counts = df["delivered_date"].isna().groupby(df["supplier"]).sum()
    closed["on_time"] = (closed["delivered_date"] <= closed["promised_date"]).astype(int)
    closed["lead"] = (closed["delivered_date"] - closed["order_date"]).dt.days
    g = closed.groupby("supplier")
    t = pd.DataFrame({
        "n": g.size(), "on_time_n": g["on_time"].sum(), "spend": g["spend"].sum(),
        "p50": g["lead"].quantile(0.5), "p90": g["lead"].quantile(0.9),
        "defect_rate": g["qty_rejected"].sum() / g["qty"].sum(),
    })
    cat_share = closed.groupby(["category", "supplier"])["spend"].sum() / closed.groupby("category")["spend"].sum().reindex(
        closed.groupby(["category", "supplier"])["spend"].sum().index.get_level_values(0)).to_numpy()
    t["concentration"] = cat_share.groupby("supplier").max()
    scored = t[t["n"] >= MIN_DELIVERIES].copy()
    lower = proportion_confint(scored["on_time_n"], scored["n"], alpha=0.05, method="wilson")[0]
    scored["c_on_time"] = _scale(1 - pd.Series(lower, index=scored.index))
    scored["c_spread"] = _scale(scored["p90"] / scored["p50"])
    scored["c_defects"] = _scale(scored["defect_rate"])
    scored["c_conc"] = _scale(scored["concentration"])
    scored["score"] = (WEIGHTS["on_time"] * scored["c_on_time"] + WEIGHTS["lead_time_spread"] * scored["c_spread"]
                       + WEIGHTS["defects"] * scored["c_defects"] + WEIGHTS["concentration"] * scored["c_conc"])
    ranked = scored.sort_values("score", ascending=False)
    return {"top3": sorted(ranked.index[:3].tolist()),
            "single_source": sorted(t.index[t["concentration"] >= 0.999].tolist()),
            "unscored": sorted(t.index[t["n"] < MIN_DELIVERIES].tolist()),
            "open_orders": int(open_counts.sum()), "weights_sum": float(sum(WEIGHTS.values()))}


def check(result: dict) -> None:
    assert result["top3"] == sorted(TRUTH["high_risk"]), result
    assert result["single_source"] == [TRUTH["single_source"]], result
    assert result["unscored"] == ["S25"] and result["open_orders"] > 0, result
    assert abs(result["weights_sum"] - 1.0) < 1e-9, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``timestamp`` and ``measure``
#: are many: order_date and spend bind the placeholders, the other columns are named.
ROLES = {"dimension": "supplier", "timestamp": "order_date", "measure": "spend", "unit_id": "po_number",
         "outcome": "on_time"}
SQL_PARAMS: dict = {}


def _expect_score(out, ref) -> None:
    assert set(out["supplier"].head(3)) == set(ref["top3"]), list(out["supplier"].head(3))
    assert set(ref["unscored"]).isdisjoint(out["supplier"])


def _expect_per_supplier(out, ref) -> None:
    conc = out.set_index("supplier")["categories"]
    assert (out["deliveries"] >= 20).all() and set(ref["unscored"]).isdisjoint(out["supplier"])


SQL_EXPECT = {"score": _expect_score, "per_supplier": _expect_per_supplier}
