"""Three thousand expense lines with four planted rule hits.

Employee E042 posts 25 lines on weekends (nobody else does); ten vendor-amount
pairs recur within a day; six round amounts sit just under the 5,000 approval
limit; vendor "Acme Supplies" bills only amounts between 1,000 and 1,999, so its
first digit is always 1 and it fails the Benford goodness-of-fit test.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"weekend_entries": 25, "weekend_employee": "E042", "near_duplicate_pairs": 10, "under_limit_entries": 6,
         "benford_vendor": "Acme Supplies"}
APPROVAL_LIMIT = 5_000.0
BENFORD = np.log10(1 + 1 / np.arange(1, 10))
VENDORS = ["Northwind Travel", "Globex Cloud", "Initech Catering", "Umbrella Office", "Stark Hardware",
           "Wayne Consulting", "Hooli Events", "Vandelay Imports"]
N_BASE = 2_650
N_ACME = 300


def _weekday(r: np.random.Generator, n: int) -> pd.DatetimeIndex:
    days = pd.bdate_range("2026-01-05", "2026-09-25")
    return pd.DatetimeIndex(days[r.integers(0, len(days), n)])


def _amount(r: np.random.Generator, n: int) -> np.ndarray:
    a = np.round(r.lognormal(5.5, 1.4, n), 2)
    a = np.clip(a, 5, 40_000)
    band = (a >= APPROVAL_LIMIT * 0.98) & (a < APPROVAL_LIMIT)
    a[band] = a[band] * 0.9                                 # keep the base out of the under-limit band
    return a


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    emp = np.array([f"E{i:03d}" for i in range(1, 61)])
    base = pd.DataFrame({"employee_id": emp[r.integers(0, 60, N_BASE)],
                         "vendor": np.array(VENDORS)[r.integers(0, len(VENDORS), N_BASE)],
                         "expense_date": _weekday(r, N_BASE), "amount": _amount(r, N_BASE)})
    base = base[base["employee_id"] != TRUTH["weekend_employee"]].reset_index(drop=True)
    acme = pd.DataFrame({"employee_id": emp[r.integers(0, 60, N_ACME)], "vendor": TRUTH["benford_vendor"],
                         "expense_date": _weekday(r, N_ACME), "amount": np.round(r.uniform(1_000, 1_999.99, N_ACME), 2)})
    acme = acme[acme["employee_id"] != TRUTH["weekend_employee"]].reset_index(drop=True)
    saturdays = pd.date_range("2026-01-10", "2026-09-19", freq="W-SAT")
    weekend = pd.DataFrame({"employee_id": TRUTH["weekend_employee"],
                            "vendor": np.array(VENDORS)[r.integers(0, len(VENDORS), TRUTH["weekend_entries"])],
                            "expense_date": pd.DatetimeIndex(saturdays[r.choice(len(saturdays), TRUTH["weekend_entries"], replace=False)]),
                            "amount": _amount(r, TRUTH["weekend_entries"])})
    dup_src = base.sample(TRUTH["near_duplicate_pairs"], random_state=seed).copy()
    dup_src["expense_date"] = dup_src["expense_date"] + pd.to_timedelta(r.integers(-1, 2, len(dup_src)), unit="D")
    dup_src["expense_date"] = dup_src["expense_date"].where(dup_src["expense_date"].dt.dayofweek < 5,
                                                            dup_src["expense_date"] - pd.Timedelta(days=2))
    under = pd.DataFrame({"employee_id": emp[r.integers(0, 60, TRUTH["under_limit_entries"])],
                          "vendor": np.array(VENDORS)[r.integers(0, len(VENDORS), TRUTH["under_limit_entries"])],
                          "expense_date": _weekday(r, TRUTH["under_limit_entries"]),
                          "amount": [4_990.0, 4_950.0, 4_980.0, 4_900.0, 4_960.0, 4_970.0]})
    under = under[under["employee_id"] != TRUTH["weekend_employee"]]
    df = pd.concat([base, acme, weekend, dup_src, under], ignore_index=True)
    df = df.sample(frac=1.0, random_state=seed).reset_index(drop=True)
    df.insert(0, "expense_id", [f"X{i:05d}" for i in range(1, len(df) + 1)])
    return df


def reference(df: pd.DataFrame, approval_limit: float = APPROVAL_LIMIT) -> dict:
    d = df.copy()
    weekend = d[d["expense_date"].dt.dayofweek >= 5]
    by_emp = weekend.groupby("employee_id").size().sort_values(ascending=False)
    # near-duplicates: same vendor and amount within one day, counted once per pair
    s = d.sort_values(["vendor", "amount", "expense_date"])
    same = (s["vendor"].eq(s["vendor"].shift()) & s["amount"].eq(s["amount"].shift())
            & (s["expense_date"] - s["expense_date"].shift()).abs().le(pd.Timedelta(days=1)))
    pairs = int(same.sum())
    band = d[(d["amount"] >= approval_limit * 0.98) & (d["amount"] < approval_limit) & (d["amount"] % 10 == 0)]
    benford = {}
    for vendor, g in d.groupby("vendor"):
        if len(g) < 200:
            continue
        first = g["amount"].abs().astype(str).str.lstrip("0.").str[0].astype(int)
        counts = np.bincount(first, minlength=10)[1:10]
        gof = stats.chisquare(counts, BENFORD * len(g))
        benford[vendor] = {"mad": float(np.abs(counts / len(g) - BENFORD).mean()), "p": float(gof.pvalue), "n": int(len(g))}
    flagged = sorted(v for v, b in benford.items() if b["p"] < 0.001)
    return {"weekend_entries": int(len(weekend)), "weekend_employee": str(by_emp.index[0]) if len(by_emp) else None,
            "weekend_top_count": int(by_emp.iloc[0]) if len(by_emp) else 0, "near_duplicate_pairs": pairs,
            "under_limit_entries": int(len(band)), "benford_mad": benford, "benford_flagged": flagged}


def check(result: dict) -> None:
    assert abs(result["weekend_entries"] - TRUTH["weekend_entries"]) <= 2, result
    assert result["weekend_employee"] == TRUTH["weekend_employee"], result
    assert abs(result["near_duplicate_pairs"] - TRUTH["near_duplicate_pairs"]) <= 2, result
    assert abs(result["under_limit_entries"] - TRUTH["under_limit_entries"]) <= 2, result
    assert result["benford_flagged"] == [TRUTH["benford_vendor"]], result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "amount", "timestamp": "expense_date", "item": "vendor", "unit_id": "employee_id"}
SQL_PARAMS: dict = {}


def _expect_weekend(out, ref) -> None:
    assert out["submitter"].iloc[0] == ref["weekend_employee"]
    assert abs(int(out["weekend_lines"].iloc[0]) - ref["weekend_top_count"]) <= 2


def _expect_near_duplicates(out, ref) -> None:
    assert abs(len(out) - ref["near_duplicate_pairs"]) <= 2, len(out)


def _expect_under_limit(out, ref) -> None:
    assert abs(len(out) - ref["under_limit_entries"]) <= 2, len(out)


def _expect_benford(out, ref) -> None:
    assert out["vendor"].iloc[0] == TRUTH["benford_vendor"], list(out["vendor"])


SQL_EXPECT = {"weekend": _expect_weekend, "near_duplicates": _expect_near_duplicates,
              "under_limit": _expect_under_limit, "benford_test": _expect_benford}
