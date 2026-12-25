"""Three hundred twelve-month contracts recognised monthly; sixteen carry a planted exception.

Clean contracts are billed in full at start and recognised straight-line. Seven are
billed only half up front so cumulative recognition overtakes billing; four have a
row dated the month before start (in place of the last month); five recognise
front-loaded then back-loaded amounts that are never value / term. Each planted
contract fails exactly one rule, so the counts are exact.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"over_recognised": 7, "before_start": 4, "schedule_mismatch": 5, "clean_contracts_tie_out": True}
N_CONTRACTS, TERM = 300, 12


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    ids = np.arange(1, N_CONTRACTS + 1)
    over = ids[:TRUTH["over_recognised"]]
    before = ids[TRUTH["over_recognised"]:TRUTH["over_recognised"] + TRUTH["before_start"]]
    mismatch = ids[TRUTH["over_recognised"] + TRUTH["before_start"]:][:TRUTH["schedule_mismatch"]]
    rows = []
    for cid in ids:
        value = float(r.integers(12, 120) * 1_200)         # divisible by 12 so straight-line is exact
        start = pd.Timestamp("2025-01-01") + pd.DateOffset(months=int(r.integers(0, 10)))
        monthly = value / TERM
        billed = value if cid not in over else value / 2
        periods = [start + pd.DateOffset(months=k) for k in range(TERM)]
        if cid in before:                                   # the early row replaces the last one: total unchanged
            periods = [start - pd.DateOffset(months=1)] + periods[:-1]
        for k, p in enumerate(periods):
            # a mismatch is front-loaded then back-loaded, so the total still equals the value
            amt = monthly * ((1.15 if k < TERM // 2 else 0.85) if cid in mismatch else 1.0)
            rows.append((f"K{cid:04d}", start, TERM, value, "USD", p, round(amt, 2), billed))
    df = pd.DataFrame(rows, columns=["contract_id", "start_date", "term_months", "contract_value", "currency",
                                     "period", "recognised_amount", "billed_to_date"])
    # the ledger's own total per period, which the recognised lines must tie to (derived, no draw)
    df["ledger_total"] = df.groupby("period")["recognised_amount"].transform("sum")
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    d = df.sort_values(["contract_id", "period"]).copy()
    assert d.groupby("contract_id")["currency"].nunique().max() == 1
    d["expected"] = d["contract_value"] / d["term_months"]
    d["cum_recognised"] = d.groupby("contract_id")["recognised_amount"].cumsum()
    mismatch = d[(d["recognised_amount"] - d["expected"]).abs() > 1.0]
    before = d[d["period"].dt.to_period("M") < d["start_date"].dt.to_period("M")]
    over = d[d["cum_recognised"] > d["billed_to_date"] + 0.01]
    flagged = set(mismatch["contract_id"]) | set(before["contract_id"]) | set(over["contract_id"])
    clean = d[~d["contract_id"].isin(flagged)]
    deferred = clean["billed_to_date"] - clean["cum_recognised"]
    return {"over_recognised": int(over["contract_id"].nunique()), "before_start": int(before["contract_id"].nunique()),
            "schedule_mismatch": int(mismatch["contract_id"].nunique()), "contracts_with_exception": len(flagged),
            "clean_contracts_tie_out": bool((deferred >= -0.01).all()),
            "deferred_balance_clean": float(clean.groupby("contract_id").tail(1).eval("billed_to_date - cum_recognised").sum())}


def check(result: dict) -> None:
    for k in ("over_recognised", "before_start", "schedule_mismatch"):
        assert result[k] == TRUTH[k], (k, result)
    assert result["contracts_with_exception"] == sum(TRUTH[k] for k in ("over_recognised", "before_start", "schedule_mismatch")), result
    assert result["clean_contracts_tie_out"] is True, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun). ``measure`` and ``timestamp``
#: are many; the queries name the other bound columns (recognised_amount, billed_to_date, term_months, start_date).
ROLES = {"unit_id": "contract_id", "timestamp": "period", "measure": "contract_value", "dimension": "currency"}
SQL_PARAMS: dict = {}
SQL_MAY_BE_EMPTY = ("deferred_balance",)      # no clean contract may show a negative deferred balance


def _expect_within_billing(out, ref) -> None:
    assert out["contract_id"].nunique() == ref["over_recognised"], out["contract_id"].nunique()


def _expect_before_start(out, ref) -> None:
    assert out["contract_id"].nunique() == ref["before_start"], out["contract_id"].nunique()


def _expect_schedule(out, ref) -> None:
    assert out.loc[out["mismatch"], "contract_id"].nunique() == ref["schedule_mismatch"]


def _expect_ledger_tie(out, ref) -> None:
    assert bool(out["ties_out"].all())


def _expect_deferred(out, ref) -> None:
    assert len(out) == 0, out.head()


SQL_EXPECT = {"within_billing": _expect_within_billing, "before_start": _expect_before_start,
              "schedule": _expect_schedule, "ledger_tie": _expect_ledger_tie, "deferred_balance": _expect_deferred}
