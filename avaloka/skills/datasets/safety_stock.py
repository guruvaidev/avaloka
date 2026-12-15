"""A year of daily demand and per-order lead times for 12 SKUs with known parameters.

The first three SKUs have fixed planted parameters so their safety stock and
reorder point can be checked within ten per cent of the parameter values (the
sample moments of 365 days and ~180 lead times carry that much noise); SKU003 has a small demand
variance and a large lead-time variance, so lead time dominates its buffer.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N_SKUS, N_DAYS = 12, 365
SERVICE_LEVEL = 0.95
TRUTH = {"service_level": 0.95, "named_skus": ["SKU001", "SKU002", "SKU003"], "tolerance": 0.10,
         "lead_time_dominated_sku": "SKU003"}
# (mean daily demand, sd daily demand, mean lead time days, sd lead time days)
NAMED = {"SKU001": (50.0, 10.0, 7.0, 0.3), "SKU002": (20.0, 6.0, 10.0, 2.0), "SKU003": (40.0, 3.0, 12.0, 4.0)}


def _params(r: np.random.Generator) -> dict[str, tuple[float, float, float, float]]:
    out = dict(NAMED)
    for k in range(4, N_SKUS + 1):
        d = r.uniform(10, 80)
        out[f"SKU{k:03d}"] = (d, d * r.uniform(0.15, 0.4), r.uniform(5, 15), r.uniform(0.5, 3.0))
    return out


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    params = _params(r)
    days = pd.date_range("2026-01-01", periods=N_DAYS, freq="D")
    rows = []
    for sku, (d, sd, lt, sd_lt) in params.items():
        demand = np.clip(r.normal(d, sd, N_DAYS), 0, None).round()
        # a replenishment order every other day with its observed lead time
        order_days = set(range(int(r.integers(0, 2)), N_DAYS, 2))
        for i, day in enumerate(days):
            lead = round(float(np.clip(r.normal(lt, sd_lt), 1, None)), 1) if i in order_days else np.nan
            rows.append((sku, day, int(demand[i]), lead))
    return pd.DataFrame(rows, columns=["sku", "date", "units", "lead_time_days"])


def expected(sku: str) -> dict:
    d, sd, lt, sd_lt = NAMED[sku]
    z = stats.norm.ppf(SERVICE_LEVEL)
    ss = z * np.sqrt(lt * sd ** 2 + d ** 2 * sd_lt ** 2)
    return {"safety_stock": float(ss), "reorder_point": float(d * lt + ss)}


def reference(df: pd.DataFrame, service_level: float = SERVICE_LEVEL) -> dict:
    z = float(stats.norm.ppf(service_level))
    daily = df.pivot_table(index="sku", columns="date", values="units", aggfunc="sum").fillna(0.0)
    out = {}
    for sku, series in daily.iterrows():
        if len(series) < 12:
            out[sku] = {"status": "insufficient_history"}
            continue
        lt = df.loc[df["sku"] == sku, "lead_time_days"].dropna()
        d, sd = float(series.mean()), float(series.std(ddof=1))
        skew = float(stats.skew(series))
        zero_share = float((series == 0).mean())
        L, sd_L = (float(lt.mean()), float(lt.std(ddof=1))) if len(lt) >= 2 else (np.nan, 0.0)
        demand_term, lead_term = L * sd ** 2, d ** 2 * sd_L ** 2
        ss = z * np.sqrt(demand_term + lead_term)
        out[sku] = {"status": "ok" if skew <= 1.0 and zero_share <= 0.3 else "intermittent",
                    "mean_demand": d, "sd_demand": sd, "lead_time": L, "sd_lead_time": sd_L,
                    "safety_stock": float(ss), "reorder_point": float(d * L + ss),
                    "dominant": "lead_time" if lead_term > demand_term else "demand"}
    return {"service_level": service_level, "service_level_kind": "cycle", "unit": "day", "skus": out}


def check(result: dict) -> None:
    skus = result["skus"]
    for sku in TRUTH["named_skus"]:
        got, want = skus[sku], expected(sku)
        assert got["status"] == "ok", (sku, got)
        for key in ("safety_stock", "reorder_point"):
            assert abs(got[key] - want[key]) <= TRUTH["tolerance"] * want[key], (sku, key, got[key], want[key])
    assert skus[TRUTH["lead_time_dominated_sku"]]["dominant"] == "lead_time", skus["SKU003"]
    assert all(s["dominant"] == "demand" for k, s in skus.items() if k in ("SKU001",)), skus["SKU001"]


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "sku", "measure": "units", "timestamp": "date", "lead_time": "lead_time_days"}
SQL_PARAMS: dict = {}


def _expect_formula(out, ref) -> None:
    rows = out.set_index("sku")
    assert rows.loc[TRUTH["lead_time_dominated_sku"], "dominant_term"] == "lead_time"
    for sku in TRUTH["named_skus"]:
        want = ref["skus"][sku]
        assert abs(float(rows.loc[sku, "safety_stock"]) - want["safety_stock"]) <= 0.02 * want["safety_stock"], sku
        assert abs(float(rows.loc[sku, "reorder_point"]) - want["reorder_point"]) <= 0.02 * want["reorder_point"], sku


SQL_EXPECT = {"formula": _expect_formula}
