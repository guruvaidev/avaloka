"""Weekly units for 200 SKUs over 13 weeks; twenty decline 3% a week, the rest drift.

The non-declining SKUs have zero expected slope but a wide range of volatility,
so ranking by raw slope would admit noisy flat SKUs into the top twenty; ranking
by t does not. A fourteenth, partial week is included so the incomplete-period
guard has something to drop.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm

from ._common import as_dataset, rng

SEED = 20261129
N_SKUS, N_WEEKS, N_DECLINING = 200, 13, 20
TRUTH = {"declining_skus": 20, "weekly_decline": 0.03, "min_recall_top20": 18, "max_false_top20": 2}


def declining_skus() -> list[str]:
    return [f"SKU{k:04d}" for k in range(1, N_DECLINING + 1)]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    weeks = pd.date_range("2026-07-06", periods=N_WEEKS + 1, freq="W-MON")   # the last one is partial
    rows = []
    for k in range(1, N_SKUS + 1):
        sku = f"SKU{k:04d}"
        level = r.uniform(50, 2000)
        declining = k <= N_DECLINING
        # declining SKUs are ordinary sellers (moderate noise); the flat ones range
        # from steady to very noisy, which is what lets raw slope mislead
        sigma = r.uniform(0.03, 0.10) if declining else r.uniform(0.03, 0.25)
        slope = -TRUTH["weekly_decline"] if declining else 0.0
        for i, w in enumerate(weeks):
            units = level * np.exp(slope * i + r.normal(0, sigma))
            if i == N_WEEKS:                       # partial week: two days of sales only
                units *= 2 / 7
            rows.append((sku, w, int(round(units))))
    df = pd.DataFrame(rows, columns=["sku", "week", "units"])
    # the export ends mid-week: the last timestamp is two days into the final week
    df["week"] = df["week"].where(df["week"] != weeks[-1], weeks[-1] + pd.Timedelta(days=1))
    return df


def reference(df: pd.DataFrame, top_n: int = 20) -> dict:
    weeks = sorted(df["week"].unique())
    last_start = pd.Timestamp(weeks[-1]).normalize() - pd.Timedelta(days=pd.Timestamp(weeks[-1]).weekday())
    complete = [w for w in weeks if pd.Timestamp(w) + pd.Timedelta(days=6) <= df["week"].max() + pd.Timedelta(days=6)
                and pd.Timestamp(w).weekday() == 0]
    dropped = len(weeks) - len(complete)
    d = df[df["week"].isin(complete)]
    results, excluded = [], 0
    for sku, g in d.groupby("sku"):
        g = g.sort_values("week")
        if len(g) < 8:
            excluded += 1
            continue
        x = sm.add_constant(np.arange(len(g), dtype=float))
        fit = sm.OLS(np.log1p(g["units"].to_numpy(dtype=float)), x).fit()
        results.append((sku, float(fit.params[1]), float(fit.bse[1]), float(fit.tvalues[1]), float(fit.pvalues[1])))
    table = pd.DataFrame(results, columns=["sku", "slope", "se", "t", "p"])
    from statsmodels.stats.multitest import multipletests
    table["p_adj"] = multipletests(table["p"], method="fdr_bh")[1]
    by_t = table.sort_values("t").head(top_n)
    by_slope = table.sort_values("slope").head(top_n)
    planted = set(declining_skus())
    return {"dropped_periods": dropped, "excluded_short": excluded,
            "top_by_t": by_t["sku"].tolist(), "recall_by_t": len(planted & set(by_t["sku"])),
            "recall_by_slope": len(planted & set(by_slope["sku"])),
            "significant_declines": int(((table["p_adj"] < 0.05) & (table["slope"] < 0)).sum()),
            "steepest_pct_per_week": float(1 - np.exp(by_t.iloc[0]["slope"])), "correction": "fdr_bh"}


def check(result: dict) -> None:
    assert result["dropped_periods"] == 1, result
    assert result["recall_by_t"] >= TRUTH["min_recall_top20"], result
    assert 20 - result["recall_by_t"] <= TRUTH["max_false_top20"], result
    assert result["recall_by_t"] >= result["recall_by_slope"], result     # the t-ranking is why the guard exists
    assert abs(result["steepest_pct_per_week"] - TRUTH["weekly_decline"]) < 0.03, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "sku", "measure": "units", "timestamp": "week"}
SQL_PARAMS: dict = {}


def _expect_weekly(out, ref) -> None:
    assert out["week"].nunique() == out.groupby("sku")["week"].count().max()
    assert out["week"].max() < generate(SEED)["week"].max(), "the incomplete last week must be dropped"


SQL_EXPECT = {"weekly": _expect_weekly}
