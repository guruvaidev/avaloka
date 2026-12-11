"""Customers choose into a programme on age, income and past purchases, and the
same traits raise the outcome, so the naive difference overstates the planted
effect of 5. Caliper-matched pairs on the propensity logit recover it."""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats
from sklearn.linear_model import LogisticRegression
from sklearn.neighbors import NearestNeighbors

from ._common import as_dataset, rng

SEED = 20261129
N = 3000
CALIPER_SD = 0.2
COVARIATES = ["age", "income_k", "prior_purchases"]
TRUTH = {"effect": 5.0, "naive_biased": True, "balanced_after_matching": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    age = r.normal(40, 10, N)
    income = r.normal(60, 15, N)
    prior = r.poisson(3, N)
    logit = -2 + 0.04 * (age - 40) + 0.03 * (income - 60) + 0.3 * prior
    treated = r.binomial(1, 1 / (1 + np.exp(-logit)))
    outcome = 100 + 0.5 * (age - 40) + 0.4 * (income - 60) + 2 * prior + TRUTH["effect"] * treated + r.normal(0, 5, N)
    return pd.DataFrame({"customer_id": np.arange(1, N + 1), "age": np.round(age, 1), "income_k": np.round(income, 1),
                         "prior_purchases": prior, "enrolled": treated, "spend": np.round(outcome, 2)})


def _smd(a: pd.DataFrame, b: pd.DataFrame) -> dict:
    out = {}
    for c in COVARIATES:
        pooled = np.sqrt((a[c].var(ddof=1) + b[c].var(ddof=1)) / 2)
        out[c] = float((a[c].mean() - b[c].mean()) / pooled)
    return out


def reference(df: pd.DataFrame) -> dict:
    X, t = df[COVARIATES].astype(float), df["enrolled"].astype(int)
    model = LogisticRegression(C=1e6, max_iter=1000).fit(X, t)
    logit = model.decision_function(X)
    tr, co = df[t == 1].copy(), df[t == 0].copy()
    tr["logit"], co["logit"] = logit[t == 1], logit[t == 0]
    caliper = CALIPER_SD * logit.std(ddof=1)
    nn = NearestNeighbors(n_neighbors=5).fit(co[["logit"]].values)
    dist, idx = nn.kneighbors(tr[["logit"]].values)
    used, pairs = set(), []
    for i in np.argsort(dist[:, 0]):                   # closest treated first, controls used once
        for d, j in zip(dist[i], idx[i]):
            if d <= caliper and j not in used:
                used.add(j)
                pairs.append((tr.index[i], co.index[j]))
                break
    m_tr = df.loc[[p[0] for p in pairs]]
    m_co = df.loc[[p[1] for p in pairs]]
    diffs = m_tr["spend"].to_numpy() - m_co["spend"].to_numpy()
    se = diffs.std(ddof=1) / np.sqrt(len(diffs))
    tcrit = stats.t.ppf(0.975, len(diffs) - 1)
    ci = [float(diffs.mean() - tcrit * se), float(diffs.mean() + tcrit * se)]
    naive = float(tr["spend"].mean() - co["spend"].mean())
    smd_after = _smd(m_tr, m_co)
    return {"effect": float(diffs.mean()), "ci": ci, "naive_difference": naive,
            "naive_biased": not (ci[0] <= naive <= ci[1]), "smd_before": _smd(tr, co), "smd_after": smd_after,
            "balanced_after_matching": max(abs(v) for v in smd_after.values()) < 0.1,
            "matched_pairs": len(pairs), "unmatched_treated": int(len(tr) - len(pairs)),
            "overlap": [float(min(tr["logit"].min(), co["logit"].min())), float(max(tr["logit"].max(), co["logit"].max()))],
            "wording": "estimated effect under selection-on-observables"}


def check(result: dict) -> None:
    lo, hi = result["ci"]
    assert lo <= TRUTH["effect"] <= hi, result
    assert result["naive_biased"] is TRUTH["naive_biased"] and result["naive_difference"] > hi, result
    assert result["balanced_after_matching"] is TRUTH["balanced_after_matching"], result["smd_after"]
    assert result["matched_pairs"] >= 200, result


dataset = as_dataset(generate, TRUTH)

ROLES = {"arm": "enrolled", "outcome": "spend", "measure": "income_k", "unit_id": "customer_id"}
SQL_PARAMS: dict = {}


def _expect_naive(out, ref) -> None:
    by = out.set_index("enrolled")["mean_outcome"]
    assert abs((by[1] - by[0]) - ref["naive_difference"]) < 1e-6


SQL_EXPECT = {"naive_difference": _expect_naive}
