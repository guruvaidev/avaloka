"""An HR headcount table, 6 teams × 4 tenure bands, with four cells under five.

Cell sizes are planted so exactly four cells fall below k = 5: two in one row
(legal) and one each in two rows (finance, marketing) that share a column, so
primary suppression leaves two rows with a single hidden cell and exactly two
complementary suppressions are needed. (With four primaries, one complementary
is impossible: five hidden cells cannot give every row and column a degree of
0 or 2+.)
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TEAMS = ["sales", "engineering", "support", "finance", "marketing", "legal"]
BANDS = ["<1y", "1-3y", "3-5y", "5y+"]
#: planted headcounts; the four cells under 5 are legal/<1y, legal/1-3y, finance/5y+, marketing/5y+
COUNTS = np.array([
    [40, 35, 20, 12],   # sales
    [60, 45, 30, 25],   # engineering
    [30, 22, 15, 9],    # support
    [6, 14, 10, 4],     # finance   <- one small cell: complementary lands on <1y (its smallest)
    [18, 7, 12, 2],     # marketing <- one small cell: complementary lands on 1-3y
    [3, 2, 9, 8],       # legal     <- two small cells, so the row needs nothing more
])
TRUTH = {"k": 5, "primary_suppressed": 4, "complementary_suppressed": 2, "min_published_cell": 5}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    eid = 1
    for i, team in enumerate(TEAMS):
        for j, band in enumerate(BANDS):
            for _ in range(int(COUNTS[i, j])):
                rows.append((eid, f"emp{eid}@example.com", team, band, int(r.random() < 0.15)))
                eid += 1
    df = pd.DataFrame(rows, columns=["employee_id", "email", "team", "tenure_band", "left_company"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame, k: int = 5) -> dict:
    table = pd.crosstab(df["team"], df["tenure_band"]).reindex(index=TEAMS, columns=BANDS).fillna(0).astype(int)
    suppressed = table < k
    primary = int(suppressed.values.sum())
    complementary = 0
    changed = True
    while changed:
        changed = False
        for axis in (0, 1):
            counts = suppressed.sum(axis=1 - axis)
            for label in counts[counts == 1].index:
                line = table.loc[label] if axis == 0 else table[label]
                mask = suppressed.loc[label] if axis == 0 else suppressed[label]
                candidate = line[~mask].idxmin()
                if axis == 0:
                    suppressed.loc[label, candidate] = True
                else:
                    suppressed.loc[candidate, label] = True
                complementary += 1
                changed = True
    published = table.where(~suppressed)
    totals = {"rows": (table.sum(axis=1) / 5).round().mul(5).astype(int).to_dict(),
              "cols": (table.sum(axis=0) / 5).round().mul(5).astype(int).to_dict()}
    log = [{"team": t, "tenure_band": b, "reason": "primary" if table.loc[t, b] < k else "complementary"}
           for t in TEAMS for b in BANDS if suppressed.loc[t, b]]
    return {"k": k, "primary_suppressed": primary, "complementary_suppressed": complementary,
            "min_published_cell": int(published.min().min()), "suppression_log": log,
            "every_marginal_has_two_or_none": bool(((suppressed.sum(axis=1) != 1).all()) and ((suppressed.sum(axis=0) != 1).all())),
            "rounded_totals": totals, "columns_published": ["team", "tenure_band", "headcount"]}


def check(result: dict) -> None:
    for key in ("k", "primary_suppressed", "complementary_suppressed"):
        assert result[key] == TRUTH[key], (key, result[key])
    assert result["min_published_cell"] >= TRUTH["min_published_cell"], result["min_published_cell"]
    assert result["every_marginal_has_two_or_none"] is True, result["suppression_log"]
    assert "employee_id" not in result["columns_published"] and "email" not in result["columns_published"]
    assert all(v % 5 == 0 for v in result["rounded_totals"]["rows"].values())


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"dimension": "team", "outcome": "left_company", "unit_id": "employee_id"}
SQL_PARAMS: dict = {}


def _expect_primary(out, ref) -> None:
    assert int(out["suppressed"].sum()) == ref["primary_suppressed"]


def _expect_complementary(out, ref) -> None:
    # the SQL's choice of complementary cell may differ from reference()'s, so the properties are checked:
    # at least as many hidden as the primaries, nothing published under k, every row/column has 0 or >= 2 hidden
    assert int(out["suppressed"].sum()) >= ref["primary_suppressed"] + 1
    assert int(out.loc[~out["suppressed"], "n"].min()) >= ref["k"]
    for col in ("team", "tenure_band"):
        per = out.groupby(col)["suppressed"].sum()
        assert ((per == 0) | (per >= 2)).all(), per.to_dict()


SQL_EXPECT = {"primary_suppression": _expect_primary, "complementary_suppression": _expect_complementary}
