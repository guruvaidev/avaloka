"""Two measures: a log-normal claim amount (skewed right) and a normal visit duration.

The skill must label ``claim_amount`` skewed (skewness above 1, lognormal fit
better than normal) and ``visit_minutes`` symmetric, and pick the summary for each.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
TRUTH = {"skewed_column": "claim_amount", "symmetric_column": "visit_minutes",
         "summary": {"claim_amount": "median_iqr", "visit_minutes": "mean_sd"}}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    return pd.DataFrame({
        "claim_id": np.arange(1, N + 1),
        "claim_amount": np.round(r.lognormal(mean=7.0, sigma=0.9, size=N), 2),
        "visit_minutes": np.round(r.normal(42.0, 8.0, size=N), 1),
    })


def _shape(values: np.ndarray) -> dict:
    n = len(values)
    skew = float(stats.skew(values, bias=False))
    shapiro_p = float(stats.shapiro(values).pvalue) if n <= 5000 else None
    lognormal_better = False
    if (values > 0).all():
        s, loc, scale = stats.lognorm.fit(values, floc=0)
        ll_log = stats.lognorm.logpdf(values, s, loc, scale).sum()
        mu, sd = stats.norm.fit(values)
        ll_norm = stats.norm.logpdf(values, mu, sd).sum()
        lognormal_better = bool(ll_log > ll_norm)
    skewed = abs(skew) > 1 or lognormal_better
    return {"n": n, "skewness": skew, "kurtosis": float(stats.kurtosis(values)), "shapiro_p": shapiro_p,
            "lognormal_better": lognormal_better, "skewed": bool(skewed),
            "summary": "median_iqr" if skewed else "mean_sd",
            "quantiles": {q: float(np.quantile(values, q)) for q in (0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99)},
            "zero_share": float((values == 0).mean()), "negative_share": float((values < 0).mean())}


def reference(df: pd.DataFrame) -> dict:
    out = {}
    for col in ("claim_amount", "visit_minutes"):
        v = df[col].dropna().to_numpy(dtype=float)
        out[col] = _shape(v) if len(v) >= 30 else {"n": len(v), "summary": None}
    return out


def check(result: dict) -> None:
    sk, sym = result[TRUTH["skewed_column"]], result[TRUTH["symmetric_column"]]
    assert sk["skewed"] and sk["skewness"] > 2 and sk["lognormal_better"], sk
    assert not sym["skewed"] and abs(sym["skewness"]) < 0.3 and not sym["lognormal_better"], sym
    assert sk["summary"] == TRUTH["summary"]["claim_amount"], sk
    assert sym["summary"] == TRUTH["summary"]["visit_minutes"], sym
    assert sk["shapiro_p"] is not None and sk["shapiro_p"] < 0.01, sk


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "claim_amount"}
SQL_PARAMS: dict = {}


def _expect_quantiles(out, ref) -> None:
    assert int(out["n"].iloc[0]) == ref["claim_amount"]["n"] and int(out["non_positive"].iloc[0]) == 0
    q = list(out["quantiles"].iloc[0])
    assert len(q) == 7 and q == sorted(q)


SQL_EXPECT = {"quantiles": _expect_quantiles}
