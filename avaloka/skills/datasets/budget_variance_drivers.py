"""Eight departments, five accounts, two quarters of opex lines; Q3 is 11% above Q2.

Three departments carry 80% of the increase, one department moves the other way,
and the rest share what is left. Line amounts are scaled so the department totals
are exact; the tie-out therefore holds to the cent.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"total_pct": 11.0, "top_departments": ["Engineering", "Sales", "Marketing"], "top_share": 0.8,
         "offsetting_department": "Facilities"}
DEPARTMENTS = ["Engineering", "Sales", "Marketing", "Facilities", "Finance", "Legal", "Support", "People"]
ACCOUNTS = ["salaries", "contractors", "software", "travel", "events"]
Q2_BASE = {"Engineering": 420_000, "Sales": 260_000, "Marketing": 180_000, "Facilities": 150_000,
           "Finance": 90_000, "Legal": 60_000, "Support": 120_000, "People": 70_000}
#: Share of the total Q3 increase each department carries (sums to 1).
DELTA_SHARE = {"Engineering": 0.35, "Sales": 0.25, "Marketing": 0.20, "Facilities": -0.10,
               "Finance": 0.08, "Legal": 0.07, "Support": 0.09, "People": 0.06}
LINES_PER_CELL = 6


def _lines(r: np.random.Generator, total: float, n: int) -> np.ndarray:
    w = r.uniform(0.5, 1.5, n)
    amounts = np.round(total * w / w.sum(), 2)
    amounts[-1] += round(total - amounts.sum(), 2)      # the last line absorbs rounding
    return amounts


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    total_q2 = sum(Q2_BASE.values())
    delta_total = total_q2 * TRUTH["total_pct"] / 100
    rows = []
    for dept in DEPARTMENTS:
        q2 = Q2_BASE[dept]
        q3 = q2 + delta_total * DELTA_SHARE[dept]
        acc_w = r.uniform(0.5, 1.5, len(ACCOUNTS))
        acc_w /= acc_w.sum()
        for quarter, total, start in (("Q2", q2, "2026-04-01"), ("Q3", q3, "2026-07-01")):
            dates = pd.date_range(start, periods=91, freq="D")
            for acc, share in zip(ACCOUNTS, acc_w):
                for amt in _lines(r, total * share, LINES_PER_CELL):
                    # units: a volume for the price/volume split, derived from the amount so the draws above stay put
                    rows.append((dept, acc, quarter, dates[r.integers(0, len(dates))], amt, max(1, int(round(amt / 250))), "USD"))
    df = pd.DataFrame(rows, columns=["department", "account", "quarter", "posting_date", "amount", "units", "currency"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    assert df["currency"].nunique() == 1, "mixed currencies need a rate"
    by_q = df.groupby("quarter")["amount"].sum()
    total_delta = float(by_q["Q3"] - by_q["Q2"])
    by_dept = df.pivot_table(index="department", columns="quarter", values="amount", aggfunc="sum").fillna(0.0)
    contrib = (by_dept["Q3"] - by_dept["Q2"]).sort_values(key=np.abs, ascending=False)
    tie_out = abs(float(contrib.sum()) - total_delta) <= 1.0
    positive = contrib[contrib > 0]
    cum, top = 0.0, []
    for dept, c in positive.items():
        top.append(dept)
        cum += float(c)
        if cum / total_delta >= 0.8 - 1e-9:
            break
    offsets = contrib[contrib < 0]
    return {"total_pct": float(total_delta / by_q["Q2"] * 100), "total_delta": total_delta, "tie_out": tie_out,
            "top_departments": top, "top_share": float(cum / total_delta),
            "offsetting_department": str(offsets.idxmin()) if len(offsets) else None,
            "offset_amount": float(offsets.min()) if len(offsets) else 0.0}


def check(result: dict) -> None:
    assert result["tie_out"], result
    assert abs(result["total_pct"] - TRUTH["total_pct"]) <= 0.5, result
    assert result["top_departments"] == TRUTH["top_departments"], result
    assert abs(result["top_share"] - TRUTH["top_share"]) <= 0.03, result
    assert result["offsetting_department"] == TRUTH["offsetting_department"], result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "amount", "timestamp": "posting_date", "dimension": "department", "quantity": "units"}
SQL_PARAMS: dict = {}


def _expect_tie_out(out, ref) -> None:
    assert bool(out["ties_out"].iloc[0]) is True
    assert abs(float(out["variance"].iloc[0]) - ref["total_delta"]) <= 1.0


def _expect_by_department(out, ref) -> None:
    piv = out.pivot(index="department", columns="period", values="amount")
    contrib = (piv.iloc[:, 1] - piv.iloc[:, 0])
    assert contrib.idxmin() == ref["offsetting_department"]
    assert set(contrib.nlargest(3).index) == set(ref["top_departments"])


SQL_EXPECT = {"tie_out": _expect_tie_out, "by_department": _expect_by_department}
