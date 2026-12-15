"""An orders delivery with four planted contract violations.

Against ``CONTRACT``: ``customer_id`` arrives as ``cust_id`` (rename),
``quantity`` arrives as strings (type change), twelve ``amount`` rows exceed the
range, and ``status`` carries a value the allowed set lacks (``on_hold``).
"""

from __future__ import annotations

from difflib import SequenceMatcher

import numpy as np
import pandas as pd

from avaloka.stats import infer_role

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"renamed_column": ["customer_id", "cust_id"], "type_changed_column": "quantity",
         "out_of_range_rows": 12, "new_category": {"column": "status", "value": "on_hold"}}

CONTRACT = {
    "order_id": {"role": "id", "nullable": False},
    "customer_id": {"role": "numeric", "nullable": False},
    "order_date": {"role": "datetime", "nullable": False},
    "quantity": {"role": "numeric", "nullable": False, "min": 1, "max": 500},
    "amount": {"role": "numeric", "nullable": False, "min": 0, "max": 10000},
    "status": {"role": "categorical", "nullable": False, "allowed": ["new", "shipped", "cancelled", "returned"]},
}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    n = 800
    amount = np.round(r.gamma(2.0, 200.0, n), 2)
    amount[r.choice(n, TRUTH["out_of_range_rows"], replace=False)] = np.round(r.uniform(10001, 50000, 12), 2)
    status = r.choice(["new", "shipped", "cancelled", "returned"], n, p=[0.3, 0.5, 0.1, 0.1]).astype(object)
    status[r.choice(n, 9, replace=False)] = "on_hold"
    return pd.DataFrame({
        "order_id": np.arange(500000, 500000 + n),
        "cust_id": r.integers(1, 400, n),
        "order_date": pd.date_range("2026-06-01", periods=n, freq="45min"),
        "quantity": r.integers(1, 40, n).astype(str),
        "amount": amount,
        "status": status,
    })


def reference(df: pd.DataFrame) -> dict:
    n = len(df)
    missing = [c for c in CONTRACT if c not in df.columns]
    extra = [c for c in df.columns if c not in CONTRACT]
    renames = []
    for m in missing:
        best = max(extra, key=lambda e: SequenceMatcher(None, m, e).ratio(), default=None)
        if best and SequenceMatcher(None, m, best).ratio() >= 0.6:
            renames.append([m, best])
    type_changes, out_of_range, new_categories, passed = [], {}, {}, []
    for col, rule in CONTRACT.items():
        if col not in df.columns:
            continue
        s = df[col]
        role = infer_role(s, n)
        want = rule["role"]
        # judged on content: a numeric column delivered as strings of numbers
        # infers as categorical, whatever the dtype; an id may infer as id or numeric
        ok = role in ("id", "numeric") if want == "id" else role == want
        (passed.append(f"{col}:type") if ok else type_changes.append(col))
        if "min" in rule and role == "numeric":
            bad = int(((s < rule["min"]) | (s > rule["max"])).sum())
            if bad:
                out_of_range[col] = bad
            else:
                passed.append(f"{col}:range")
        if "allowed" in rule:
            unseen = s[~s.isin(rule["allowed"])].value_counts()
            if len(unseen):
                new_categories[col] = {str(k): int(v) for k, v in unseen.items()}
            else:
                passed.append(f"{col}:allowed")
        if not rule["nullable"] and s.isna().sum() == 0:
            passed.append(f"{col}:not_null")
    return {"missing": missing, "extra": extra, "renames": renames, "type_changes": type_changes,
            "out_of_range": out_of_range, "new_categories": new_categories, "passed": passed}


def check(result: dict) -> None:
    assert result["renames"] == [TRUTH["renamed_column"]], result
    assert result["type_changes"] == [TRUTH["type_changed_column"]], result
    assert result["out_of_range"] == {"amount": TRUTH["out_of_range_rows"]}, result
    nc = TRUTH["new_category"]
    assert list(result["new_categories"].get(nc["column"], {})) == [nc["value"]], result
    assert "order_id:type" in result["passed"] and "order_date:type" in result["passed"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "order_id", "measure": "amount", "dimension": "status", "timestamp": "order_date"}
SQL_PARAMS = {"contract_columns": list(CONTRACT), "measure_min": CONTRACT["amount"]["min"],
              "measure_max": CONTRACT["amount"]["max"], "allowed_values": CONTRACT["status"]["allowed"]}


def _expect_schema_diff(out, ref) -> None:
    kinds = dict(zip(out["kind"], out["column_name"]))
    assert kinds == {"missing": "customer_id", "unexpected": "cust_id"}, kinds


def _expect_value_rules(out, ref) -> None:
    assert int(out["out_of_range"].iloc[0]) == ref["out_of_range"]["amount"]
    assert int(out["unexpected_values"].iloc[0]) == sum(ref["new_categories"]["status"].values())


SQL_EXPECT = {"schema_diff": _expect_schema_diff, "value_rules": _expect_value_rules}
