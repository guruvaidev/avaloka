"""A source table and its copy, stacked under a ``side`` column, with planted gaps.

Seven source rows never reached the target, three target rows have no source,
eleven rows differ in ``amount`` or ``status``; every planted gap sits in the
``east`` partition so the control totals locate it.
"""

from __future__ import annotations

import hashlib

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N = 1200
TRUTH = {"missing_in_target": 7, "extra_in_target": 3, "changed": 11, "partitions_off": ["east"]}
TOLERANCE = 0.005
KEY, PARTITION, MEASURE = "order_id", "region", "amount"


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    source = pd.DataFrame({
        KEY: np.arange(10_000, 10_000 + N),
        PARTITION: r.choice(["north", "south", "west"], N),
        "status": r.choice(["open", "shipped", "closed"], N),
        MEASURE: np.round(r.gamma(2.0, 50.0, N), 2),
    })
    east = r.choice(N, 120, replace=False)
    source.loc[east, PARTITION] = "east"
    target = source.copy()
    east_rows = source.index[source[PARTITION] == "east"].to_numpy()
    picks = r.choice(east_rows, 7 + 11, replace=False)
    target = target.drop(index=picks[:7])                              # missing in target
    changed = picks[7:]
    target.loc[changed[:6], MEASURE] = target.loc[changed[:6], MEASURE] + 10.0
    target.loc[changed[6:], "status"] = "cancelled"
    extra = pd.DataFrame({KEY: [99_001, 99_002, 99_003], PARTITION: "east", "status": "open",
                          MEASURE: [12.5, 40.0, 7.25]})
    target = pd.concat([target, extra], ignore_index=True)
    # rounding noise within tolerance on a few rows must not count as a change
    noise = r.choice(target.index[target[PARTITION] == "north"], 5, replace=False)
    target.loc[noise, MEASURE] = target.loc[noise, MEASURE] + 0.001
    return pd.concat([source.assign(side="source"), target.assign(side="target")], ignore_index=True)


def _hash_row(values) -> str:
    return hashlib.md5("|".join("∅" if pd.isna(v) else str(v).strip() for v in values).encode()).hexdigest()


def reference(df: pd.DataFrame) -> dict:
    src = df[df["side"] == "source"].drop(columns="side").set_index(KEY)
    tgt = df[df["side"] == "target"].drop(columns="side").set_index(KEY)
    assert src.index.is_unique and tgt.index.is_unique
    missing = sorted(set(src.index) - set(tgt.index))
    extra = sorted(set(tgt.index) - set(src.index))
    both = sorted(set(src.index) & set(tgt.index))
    cols = [c for c in src.columns]
    changed, within_tolerance = [], 0
    for k in both:
        a, b = src.loc[k, cols], tgt.loc[k, cols]
        if _hash_row(a) == _hash_row(b):
            continue
        diff_cols = [c for c in cols if not (pd.isna(a[c]) and pd.isna(b[c])) and str(a[c]).strip() != str(b[c]).strip()]
        if diff_cols == [MEASURE] and abs(float(a[MEASURE]) - float(b[MEASURE])) <= TOLERANCE:
            within_tolerance += 1
            continue
        changed.append({KEY: int(k), "first_diff": diff_cols[0]})
    totals = pd.concat([src.groupby(PARTITION)[MEASURE].agg(["count", "sum"]).add_prefix("source_"),
                        tgt.groupby(PARTITION)[MEASURE].agg(["count", "sum"]).add_prefix("target_")], axis=1).fillna(0)
    totals["count_delta"] = totals["target_count"] - totals["source_count"]
    totals["sum_delta"] = (totals["target_sum"] - totals["source_sum"]).round(2)
    off = sorted(totals.index[(totals["count_delta"] != 0) | (totals["sum_delta"].abs() > TOLERANCE * totals["source_count"])])
    return {"missing_in_target": len(missing), "extra_in_target": len(extra), "changed": len(changed),
            "within_tolerance": within_tolerance, "raw_count_difference": int(len(tgt) - len(src)),
            "partitions_off": [str(p) for p in off], "changed_rows": changed}


def check(result: dict) -> None:
    for k in ("missing_in_target", "extra_in_target", "changed"):
        assert result[k] == TRUTH[k], (k, result[k])
    assert result["partitions_off"] == TRUTH["partitions_off"], result["partitions_off"]
    assert result["extra_in_target"] - result["missing_in_target"] == result["raw_count_difference"], result
    assert result["within_tolerance"] == 5, result["within_tolerance"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"key": "order_id", "measure": "amount", "dimension": "region", "timestamp": "order_id"}
SQL_PARAMS: dict = {}


def _expect_anti(out, ref) -> None:
    assert len(out) == ref["missing_in_target"] + ref["extra_in_target"]


def _expect_hash(out, ref) -> None:
    assert len(out) >= ref["changed"]          # exact-hash compare has no tolerance; reference tolerates 0.001


SQL_EXPECT = {"anti_joins": _expect_anti, "row_hash": _expect_hash}
