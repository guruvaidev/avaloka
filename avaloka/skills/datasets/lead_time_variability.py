"""Closed and open purchase orders for six suppliers; S4 shares the median but has twice the p90.

Lead times are log-normal. Five suppliers share one shape; S4 has the same median
and a wider spread, so a mean-based comparison understates it, a median-based one
misses it, and a location test (Kruskal-Wallis) does not reject: the difference is
in dispersion, which Brown-Forsythe (Levene about the median) on log lead times finds. Twenty open orders (no receipt date) are planted for the
censoring guard.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.multitest import multipletests

from ._common import as_dataset, rng

SEED = 20261129
SUPPLIERS = ["S1", "S2", "S3", "S4", "S5", "S6"]
N_PER = 400
MEDIAN_DAYS = 12.0
SIGMA_NORMAL, SIGMA_WIDE = 0.25, 0.8
N_OPEN = 20
TRUTH = {"widest_tail_supplier": "S4", "p90_ratio_min": 1.8, "dispersion_p_max": 0.01, "same_median": True,
         "location_differs": False}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    po = 50000
    for s in SUPPLIERS:
        sigma = SIGMA_WIDE if s == TRUTH["widest_tail_supplier"] else SIGMA_NORMAL
        lead = np.exp(np.log(MEDIAN_DAYS) + r.normal(0, sigma, N_PER)).round(0).clip(1)
        order = pd.Timestamp("2026-01-05") + pd.to_timedelta(r.integers(0, 300, N_PER), unit="D")
        for o, l in zip(order, lead):
            po += 1
            rows.append((po, s, o, o + pd.Timedelta(days=int(l)), "received"))
    for _ in range(N_OPEN):
        po += 1
        s = SUPPLIERS[int(r.integers(0, len(SUPPLIERS)))]
        rows.append((po, s, pd.Timestamp("2026-11-20") + pd.Timedelta(days=int(r.integers(0, 8))), pd.NaT, "open"))
    df = pd.DataFrame(rows, columns=["po_number", "supplier", "order_date", "received_date", "status"])
    # the measure the skill binds; open orders have none (derived, no draw)
    df["lead_time_days"] = (df["received_date"] - df["order_date"]).dt.days.astype("float64")
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference_supplier(p90: pd.Series) -> str:
    """The supplier the pairwise dispersion tests compare against: the one at the
    median p90 among the suppliers that are not the widest tail.

    Ranked on p90 rounded to a microsecond of a day and, within a tie, by supplier
    name (a stable sort over the name-ordered series). Two suppliers here share a
    p90 to the last bit on one platform and differ by one ulp of ``np.percentile``'s
    interpolation on another, and an unstable sort over equal keys picked S5 on
    macOS and S3 on Linux -- a different reference, a different set of pairs, and a
    golden that could not match both."""
    ranked = p90.round(6).sort_index().sort_values(kind="mergesort")
    return str(ranked.index[(len(p90) + 1) // 2 - 1])


def reference(df: pd.DataFrame) -> dict:
    open_orders = int(df["received_date"].isna().sum())
    d = df.dropna(subset=["received_date"]).copy()
    d["lead_time_days"] = (d["received_date"] - d["order_date"]).dt.days
    q = d.groupby("supplier")["lead_time_days"].agg(
        n="count", median="median", mean="mean",
        p90=lambda s: float(np.percentile(s, 90)), p95=lambda s: float(np.percentile(s, 95)),
        cv=lambda s: float(s.std(ddof=1) / s.mean()))
    tested = q[q["n"] >= 30]
    groups = [d.loc[d["supplier"] == s, "lead_time_days"].to_numpy() for s in tested.index]
    kw = stats.kruskal(*groups)                                            # location
    bf = stats.levene(*[np.log(g) for g in groups], center="median")       # dispersion (Brown-Forsythe)
    widest = tested["p90"].idxmax()
    rest_p90 = tested.drop(index=widest)["p90"].median()
    ref_supplier = reference_supplier(tested["p90"].drop(index=widest))
    pairs, ps = [], []
    if bf.pvalue < 0.05:
        for s in tested.index:
            if s == ref_supplier:
                continue
            p = stats.levene(np.log(d.loc[d["supplier"] == s, "lead_time_days"]),
                             np.log(d.loc[d["supplier"] == ref_supplier, "lead_time_days"]), center="median").pvalue
            pairs.append(s)
            ps.append(p)
    adj = dict(zip(pairs, multipletests(ps, method="holm")[1])) if ps else {}
    medians = tested["median"]
    return {"open_orders_excluded": open_orders, "day_basis": "calendar",
            "widest_tail_supplier": str(widest), "p90_ratio": float(tested.loc[widest, "p90"] / rest_p90),
            "median_ratio": float(tested.loc[widest, "median"] / medians.drop(index=widest).median()),
            "kruskal_p": float(kw.pvalue), "dispersion_p": float(bf.pvalue), "location_differs": bool(kw.pvalue < 0.05),
            "pairwise_dispersion_holm": {k: float(v) for k, v in adj.items()},
            "quantiles": tested.round(2).to_dict(orient="index")}


def check(result: dict) -> None:
    assert result["open_orders_excluded"] == N_OPEN, result["open_orders_excluded"]
    assert result["widest_tail_supplier"] == TRUTH["widest_tail_supplier"], result
    assert result["p90_ratio"] >= TRUTH["p90_ratio_min"], result["p90_ratio"]
    assert result["dispersion_p"] <= TRUTH["dispersion_p_max"], result["dispersion_p"]
    assert result["location_differs"] is TRUTH["location_differs"], result["kruskal_p"]
    assert result["pairwise_dispersion_holm"].get(TRUTH["widest_tail_supplier"], 1.0) < 0.05, result["pairwise_dispersion_holm"]
    assert 0.9 <= result["median_ratio"] <= 1.1, result["median_ratio"]       # same median, different tail


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``timestamp`` is many:
#: order_date binds the placeholder, received_date is named.
ROLES = {"measure": "lead_time_days", "dimension": "supplier", "timestamp": "order_date", "unit_id": "po_number",
         "stage": "status"}
SQL_PARAMS: dict = {}


def _expect_closed(out, ref) -> None:
    import numpy as np
    assert len(out) == N_PER * len(SUPPLIERS) and out["lead_time_days"].notna().all()
    p90 = out.groupby("supplier")["lead_time_days"].quantile(0.9)
    widest = p90.idxmax()
    assert widest == ref["widest_tail_supplier"]
    assert abs(p90[widest] / float(np.median(p90.drop(widest))) - ref["p90_ratio"]) <= 1e-9


SQL_EXPECT = {"closed_orders": _expect_closed}
