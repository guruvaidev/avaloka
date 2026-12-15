"""An order export with four planted quality defects.

``ship_date`` is 7% null, ``country`` is constant, ``order_date`` mixes ISO and
day-first formats, and three ``order_id`` values repeat. Everything else is clean
so the issue list is exactly the planted set.
"""

from __future__ import annotations

import re

import numpy as np
import pandas as pd

from avaloka.stats import profile_column, quality_report

from ._common import as_dataset, rng

SEED = 20261129
N = 1000
TRUTH = {"null_column": "ship_date", "null_share": 0.07, "constant_column": "country",
         "mixed_format_column": "order_date", "duplicate_ids": 3}
_ISO = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_DAY_FIRST = re.compile(r"^\d{2}/\d{2}/\d{4}$")


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    ids = np.arange(100000, 100000 + N)
    ids[[10, 250, 777]] = ids[[11, 251, 778]]                   # three repeated ids
    dates = pd.date_range("2026-01-01", periods=N, freq="h")
    iso = dates.strftime("%Y-%m-%d")
    dmy = dates.strftime("%d/%m/%Y")
    mixed = np.where(r.random(N) < 0.3, dmy, iso)
    ship = pd.Series(dates + pd.Timedelta(days=2)).astype(object)
    ship[r.choice(N, int(N * TRUTH["null_share"]), replace=False)] = None
    return pd.DataFrame({
        "order_id": ids,
        "order_date": mixed,
        "ship_date": ship,
        "country": "GB",
        "region": r.choice(["North", "South", "East", "West"], N),
        "amount": np.round(r.gamma(2.0, 40.0, N), 2),
    })


def reference(df: pd.DataFrame) -> dict:
    n = len(df)
    cols = [profile_column(df[c], n) for c in df.columns]
    q = quality_report(df, cols)
    by_name = {c["name"]: c for c in cols}
    mixed = []
    for c in df.columns:
        if df[c].dtype == object:
            s = df[c].dropna().astype(str)
            if not len(s):
                continue
            iso = s.map(lambda v: bool(_ISO.match(v))).mean()
            dmy = s.map(lambda v: bool(_DAY_FIRST.match(v))).mean()
            if iso > 0.05 and dmy > 0.05:
                mixed.append(c)
    dup = int(df["order_id"].duplicated().sum())
    nulls = {c["name"]: c["missing_pct"] for c in cols if c["missing"] > 0}
    return {"constant_columns": q["constant_columns"], "null_columns": nulls, "mixed_format_columns": mixed,
            "duplicate_ids": dup, "score": q["score"], "issues": [i["kind"] for i in q["issues"]],
            "roles": {k: v["role"] for k, v in by_name.items()}}


def check(result: dict) -> None:
    assert result["constant_columns"] == [TRUTH["constant_column"]], result
    assert list(result["null_columns"]) == [TRUTH["null_column"]], result
    assert abs(result["null_columns"][TRUTH["null_column"]] - TRUTH["null_share"]) < 0.005, result
    assert result["mixed_format_columns"] == [TRUTH["mixed_format_column"]], result
    assert result["duplicate_ids"] == TRUTH["duplicate_ids"], result
    assert "constant_column" in result["issues"] and result["score"] < 100, result


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "order_id", "timestamp": "order_date", "measure": "amount", "dimension": "country"}
SQL_PARAMS: dict = {}
