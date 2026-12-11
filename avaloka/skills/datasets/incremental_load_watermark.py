"""A target with 1,000 rows and a source feed with 25 late arrivals and 40 replays.

The target's watermark is its max ``updated_at``. The source holds 200 new keys
above the watermark, 25 keys whose timestamps are below it but which the target
never received (late arrivals), and 40 already-loaded keys sent again with a
newer timestamp (replays) — some of them twice. Distinct keys overall: 1,200.
"""

from __future__ import annotations

import duckdb
import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"late_arrivals": 25, "replayed_keys": 40, "distinct_keys": 1200, "target_rows_before": 1000}

_MERGE = """
CREATE OR REPLACE TABLE tgt AS
SELECT * FROM (
  SELECT *, ROW_NUMBER() OVER (PARTITION BY order_id ORDER BY updated_at DESC) AS rn
  FROM (SELECT order_id, updated_at, amount FROM tgt UNION ALL SELECT order_id, updated_at, amount FROM src)
) WHERE rn = 1
"""


def generate(seed: int = SEED) -> pd.DataFrame:
    """Target and source in one frame, told apart by ``table``."""
    r = rng(seed)
    base = pd.Timestamp("2026-05-01")
    t_ids = np.arange(1, 1001)
    t_ts = base + pd.to_timedelta(r.integers(0, 30 * 24 * 60, 1000), unit="m")
    target = pd.DataFrame({"table": "target", "order_id": t_ids, "updated_at": t_ts,
                           "amount": np.round(r.gamma(2, 30, 1000), 2)})
    wm = t_ts.max()
    late_ids = np.arange(1001, 1026)
    late = pd.DataFrame({"table": "source", "order_id": late_ids,
                         "updated_at": wm - pd.to_timedelta(r.integers(60, 5000, 25), unit="m"),
                         "amount": np.round(r.gamma(2, 30, 25), 2)})
    new_ids = np.arange(1026, 1201)
    new = pd.DataFrame({"table": "source", "order_id": new_ids,
                        "updated_at": wm + pd.to_timedelta(r.integers(1, 3000, 175), unit="m"),
                        "amount": np.round(r.gamma(2, 30, 175), 2)})
    rep_ids = r.choice(t_ids, 40, replace=False)
    rep_ids = np.concatenate([rep_ids, rep_ids[:15]])            # fifteen keys arrive twice
    replay = pd.DataFrame({"table": "source", "order_id": rep_ids,
                           "updated_at": wm + pd.to_timedelta(r.integers(1, 3000, 55), unit="m"),
                           "amount": np.round(r.gamma(2, 30, 55), 2)})
    df = pd.concat([target, late, new, replay], ignore_index=True)
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    con = duckdb.connect()
    con.register("all_rows", df)
    con.execute("CREATE TABLE tgt AS SELECT order_id, updated_at, amount FROM all_rows WHERE \"table\" = 'target'")
    con.execute("CREATE TABLE src AS SELECT order_id, updated_at, amount FROM all_rows WHERE \"table\" = 'source'")
    before = con.execute("SELECT count(*) FROM tgt").fetchone()[0]
    wm = con.execute("SELECT max(updated_at) FROM tgt").fetchone()[0]
    late = con.execute("SELECT count(*) FROM src WHERE updated_at <= ? AND order_id NOT IN (SELECT order_id FROM tgt)",
                       [wm]).fetchone()[0]
    replayed = con.execute("SELECT count(DISTINCT order_id) FROM src WHERE order_id IN (SELECT order_id FROM tgt)").fetchone()[0]
    distinct = con.execute("SELECT count(DISTINCT order_id) FROM (SELECT order_id FROM tgt UNION ALL SELECT order_id FROM src)").fetchone()[0]
    con.execute(_MERGE)
    after1 = con.execute("SELECT count(*) FROM tgt").fetchone()[0]
    con.execute(_MERGE)
    after2 = con.execute("SELECT count(*) FROM tgt").fetchone()[0]
    return {"watermark": str(wm), "late_arrivals": int(late), "replayed_keys": int(replayed),
            "distinct_keys": int(distinct), "target_rows_before": int(before), "after_run_1": int(after1),
            "after_run_2": int(after2), "idempotent": after1 == after2 == distinct}


def check(result: dict) -> None:
    for k in ("late_arrivals", "replayed_keys", "distinct_keys", "target_rows_before"):
        assert result[k] == TRUTH[k], (k, result)
    assert result["idempotent"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"key": "order_id", "timestamp": "updated_at", "measure": "amount"}
SQL_PARAMS: dict = {}


def _expect_late(out, ref) -> None:
    assert len(out) == ref["late_arrivals"]


def _expect_merge(out, ref) -> None:
    assert int(out["rows_after_merge"].iloc[0]) == int(out["distinct_keys"].iloc[0]) == ref["distinct_keys"]


SQL_EXPECT = {"late_arrivals": _expect_late, "merge_simulation": _expect_merge}
