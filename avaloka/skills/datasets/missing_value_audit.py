"""Survey-like rows: ``income`` missing at random given ``segment`` (30% for
students, 2% elsewhere) and ``pet`` with "None" as the most common honest answer.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from avaloka.stats import profile_column

from ._common import as_dataset, rng

SEED = 20261129
N = 2000
TRUTH = {"mar_column": "income", "depends_on": "segment", "high_missing_segment": "student",
         "sentinel_column": "pet", "sentinel_value": "None", "sentinel_is_top_category": True}
SENTINELS = ("n/a", "none", "-", "null", "unknown")
SENTINEL_FLOOR = 0.05


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    segment = r.choice(["student", "employed", "retired"], N, p=[0.3, 0.5, 0.2])
    income = np.round(r.lognormal(10.3, 0.5, N), 0)
    miss = r.random(N) < np.where(segment == "student", 0.30, 0.02)
    income[miss] = np.nan
    pet = r.choice(["None", "dog", "cat", "fish", "N/A"], N, p=[0.42, 0.28, 0.22, 0.06, 0.02])
    region = r.choice(["north", "south", "east", "west"], N)
    return pd.DataFrame({"respondent_id": np.arange(1, N + 1), "segment": segment, "region": region,
                         "income": income, "pet": pet})


def reference(df: pd.DataFrame) -> dict:
    n = len(df)
    profiles = {c: profile_column(df[c], n) for c in df.columns}
    sentinels = {}
    for c, p in profiles.items():
        if p["role"] != "categorical":
            continue
        vc = df[c].astype(str).str.strip().value_counts()
        for token, count in vc.items():
            if token.lower() in SENTINELS and count / n >= SENTINEL_FLOOR:
                sentinels[c] = {"value": token, "share": round(count / n, 4), "rank": int(list(vc.index).index(token) + 1)}
    numeric_missing = [c for c, p in profiles.items() if p["role"] == "numeric" and p["missing"] > 0]
    dependence = {}
    for m in numeric_missing:
        for d in [c for c, p in profiles.items() if p["role"] == "categorical" and c not in sentinels]:
            table = pd.crosstab(df[m].isna(), df[d])
            chi2, p, dof, expected = stats.chi2_contingency(table)
            v = float(np.sqrt(chi2 / (table.values.sum() * (min(table.shape) - 1))))
            dependence[(m, d)] = {"p": float(p), "cramers_v": round(v, 4), "expected_ok": bool(expected.min() >= 5),
                                  "missing_share_by_value": df.groupby(d)[m].apply(lambda s: round(s.isna().mean(), 4)).to_dict()}
    mar = [(m, d, r) for (m, d), r in dependence.items() if r["expected_ok"] and r["p"] < 0.05 and r["cramers_v"] >= 0.1]
    mar.sort(key=lambda t: -t[2]["cramers_v"])
    mar_column, depends_on, best = mar[0] if mar else (None, None, None)
    return {"mar_column": mar_column, "depends_on": depends_on,
            "high_missing_segment": max(best["missing_share_by_value"], key=best["missing_share_by_value"].get) if best else None,
            "mcar_pairs": [k for k, r in dependence.items() if r["p"] >= 0.05],
            "sentinel_column": next(iter(sentinels), None),
            "sentinel_value": next(iter(sentinels.values()))["value"] if sentinels else None,
            "sentinel_is_top_category": bool(sentinels and next(iter(sentinels.values()))["rank"] == 1),
            "dropna_rows": int(df.isna().any(axis=1).sum()), "dependence": dependence}


def check(result: dict) -> None:
    for k in ("mar_column", "depends_on", "high_missing_segment", "sentinel_column", "sentinel_value",
              "sentinel_is_top_category"):
        assert result[k] == TRUTH[k], (k, result[k])
    assert ("income", "region") in result["mcar_pairs"], result["mcar_pairs"]   # region does not drive missingness
    assert result["dropna_rows"] > 0


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "income", "dimension": "segment", "text": "pet"}
SQL_PARAMS: dict = {}


def _expect_sentinels(out, ref) -> None:
    assert out["value"].iloc[0] == ref["sentinel_value"] and int(out["rank"].iloc[0]) == 1


SQL_EXPECT = {"sentinels": _expect_sentinels}
