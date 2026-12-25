"""Orders with ``gross_revenue``, ``discount``, ``net_revenue = gross - discount``
(exact to the cent) and a ``revenue_rank`` that only shares the word.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from avaloka.stats import infer_role
from avaloka.units import read_unit

from ._common import as_dataset, rng

SEED = 20261129
N = 1500
TRUTH = {"word": "revenue", "candidates": ["gross_revenue", "net_revenue"],
         "derivable": {"net_revenue": "gross_revenue - discount"}, "excluded": ["revenue_rank"], "verdict": "ask"}
_EXCLUDED_TOKENS = {"rank", "index", "pct", "percent", "share", "id", "ratio"}
REL_TOL, ROW_SHARE = 0.005, 0.99


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    gross = np.round(r.gamma(3.0, 120.0, N), 2)
    discount = np.round(gross * r.choice([0.0, 0.05, 0.1, 0.2], N, p=[0.5, 0.2, 0.2, 0.1]), 2)
    df = pd.DataFrame({"order_id": np.arange(1, N + 1), "region": r.choice(["north", "south", "east", "west"], N),
                       "gross_revenue": gross, "discount": discount, "net_revenue": np.round(gross - discount, 2),
                       "units": r.integers(1, 12, N)})
    df["revenue_rank"] = df["gross_revenue"].rank(ascending=False, method="first").astype(int)
    return df


def _tokens(name: str) -> set[str]:
    return set(re.split(r"[^a-z0-9]+", name.lower())) - {""}


def reference(df: pd.DataFrame, word: str = "revenue") -> dict:
    roles = {c: infer_role(df[c], len(df)) for c in df.columns}
    measures = [c for c, r in roles.items() if r == "numeric"]
    named = [c for c in df.columns if word in _tokens(c)]
    excluded = [c for c in named if c not in measures or _tokens(c) & _EXCLUDED_TOKENS]
    candidates = [c for c in named if c not in excluded]
    units = {c: read_unit(c) for c in candidates}
    derivable = {}
    for a in candidates:
        for b in candidates:
            if a == b:
                continue
            for c in measures:
                if c in (a, b):
                    continue
                diff = df[b] - df[c]
                ok = (np.abs(df[a] - diff) <= REL_TOL * np.abs(df[a]).clip(lower=0.01)).mean()
                if ok >= ROW_SHARE:
                    derivable[a] = f"{b} - {c}"
    independent = [c for c in candidates if c not in derivable]
    totals = {c: round(float(df[c].sum()), 2) for c in candidates}
    differ = len(set(totals.values())) > 1
    verdict = "ask" if len(candidates) >= 2 and differ else "proceed"
    return {"word": word, "candidates": candidates, "excluded": excluded, "units": units,
            "derivable": derivable, "independent": independent, "totals": totals, "verdict": verdict}


def check(result: dict) -> None:
    assert result["candidates"] == TRUTH["candidates"], result["candidates"]
    assert result["excluded"] == TRUTH["excluded"], result["excluded"]
    assert result["derivable"] == TRUTH["derivable"], result["derivable"]
    assert result["verdict"] == TRUTH["verdict"], result
    assert result["totals"]["gross_revenue"] > result["totals"]["net_revenue"], result["totals"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "gross_revenue", "text": "region"}
SQL_PARAMS: dict = {}


def _expect_derivable(out, ref) -> None:
    assert float(out["share_within_half_pct"].iloc[0]) > 0.99


SQL_EXPECT = {"derivable": _expect_derivable}
