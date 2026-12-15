"""A type-2 customer dimension of 120 keys with three planted defects.

Four keys have a version that starts before the previous one ends (overlap), two
keys have a hole between versions (gap), and three keys have every version closed
(no current row). The rest have two or three contiguous versions ending in an
open-ended ``valid_to`` (NULL).
"""

from __future__ import annotations

import duckdb
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"overlap_keys": 4, "gap_keys": 2, "no_current_keys": 3, "keys": 120}

_W = """
  SELECT customer_id, valid_from,
         COALESCE(valid_to, TIMESTAMP '2200-01-01') AS valid_to_c, valid_to,
         LAG(COALESCE(valid_to, TIMESTAMP '2200-01-01')) OVER (PARTITION BY customer_id ORDER BY valid_from) AS prev_to,
         ROW_NUMBER() OVER (PARTITION BY customer_id ORDER BY valid_from DESC) AS rn_desc
  FROM dim"""
_SQL = "WITH w AS (" + _W + """)
SELECT
  (SELECT count(DISTINCT customer_id) FROM w WHERE prev_to IS NOT NULL AND valid_from < prev_to) AS overlap_keys,
  (SELECT count(DISTINCT customer_id) FROM w WHERE prev_to IS NOT NULL AND valid_from > prev_to) AS gap_keys,
  (SELECT count(*) FROM w WHERE rn_desc = 1 AND valid_to IS NOT NULL) AS no_current_keys,
  (SELECT count(DISTINCT customer_id) FROM w) AS keys,
  (SELECT count(*) FROM (SELECT customer_id FROM w WHERE valid_to IS NULL GROUP BY 1 HAVING count(*) > 1)) AS two_open
"""
_PIT = "SELECT max(n) FROM (SELECT customer_id, count(*) AS n FROM dim WHERE valid_from <= CAST(? AS TIMESTAMP) AND COALESCE(valid_to, TIMESTAMP '2200-01-01') > CAST(? AS TIMESTAMP) GROUP BY 1)"


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for k in range(1, TRUTH["keys"] + 1):
        n_versions = int(r.integers(2, 4))
        start = pd.Timestamp("2024-01-01") + pd.Timedelta(days=int(r.integers(0, 200)))
        bounds = [start]
        for _ in range(n_versions):
            bounds.append(bounds[-1] + pd.Timedelta(days=int(r.integers(60, 300))))
        for v in range(n_versions):
            vf, vt = bounds[v], bounds[v + 1] if v < n_versions - 1 else None
            rows.append([k, v + 1, vf, vt, r.choice(["gold", "silver", "bronze"])])
    df = pd.DataFrame(rows, columns=["customer_id", "version", "valid_from", "valid_to", "tier"])
    # overlaps: the second version starts 20 days before the first ends (keys 1-4)
    for k in (1, 2, 3, 4):
        i = df.index[(df.customer_id == k) & (df.version == 2)][0]
        df.loc[i, "valid_from"] = df.loc[i, "valid_from"] - pd.Timedelta(days=20)
    # gaps: the second version starts 15 days after the first ends (keys 5-6)
    for k in (5, 6):
        i = df.index[(df.customer_id == k) & (df.version == 2)][0]
        df.loc[i, "valid_from"] = df.loc[i, "valid_from"] + pd.Timedelta(days=15)
    # no current row: close the last version (keys 7-9)
    for k in (7, 8, 9):
        i = df.index[(df.customer_id == k)].max()
        df.loc[i, "valid_to"] = df.loc[i, "valid_from"] + pd.Timedelta(days=90)
    df["valid_from"] = pd.to_datetime(df["valid_from"])
    df["valid_to"] = pd.to_datetime(df["valid_to"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    con = duckdb.connect()
    con.register("dim", df)
    row = con.execute(_SQL).fetchone()
    out = dict(zip(["overlap_keys", "gap_keys", "no_current_keys", "keys", "two_open"], (int(v) for v in row)))
    open_marker = "NULL" if df["valid_to"].isna().any() else "9999-12-31"
    # three fixed dates plus the midpoint of every detected overlap: a sampled
    # date that misses every overlap window would prove nothing
    mids = con.execute("""
        SELECT CAST(valid_from + (prev_to - valid_from) / 2 AS DATE) FROM w
        WHERE prev_to IS NOT NULL AND valid_from < prev_to""".replace("FROM w", "FROM (" + _W + ") w")).fetchall()
    pit = {}
    for d in ["2024-06-30", "2025-03-31", "2025-12-31"] + [str(m[0]) for m in mids]:
        pit[d] = int(con.execute(_PIT, [d, d]).fetchone()[0])
    out.update(open_end_marker=open_marker, point_in_time_max_versions=pit)
    return out


def check(result: dict) -> None:
    for k in ("overlap_keys", "gap_keys", "no_current_keys", "keys"):
        assert result[k] == TRUTH[k], (k, result)
    assert result["two_open"] == 0 and result["open_end_marker"] == "NULL", result
    assert max(result["point_in_time_max_versions"].values()) == 2, result   # the planted overlaps show up


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"key": "customer_id", "timestamp": "valid_from", "dimension": "tier"}


def _overlap_midpoint() -> str:
    """A point in time inside the first planted overlap, where two versions are valid at once."""
    d = generate(SEED).sort_values(["customer_id", "valid_from"])
    d["prev_to"] = d.groupby("customer_id")["valid_to"].shift()
    o = d[d["valid_from"] < d["prev_to"]].iloc[0]
    return str(o["valid_from"] + (o["prev_to"] - o["valid_from"]) / 2)


SQL_PARAMS = {"as_of": _overlap_midpoint()}


def _expect_overlaps(out, ref) -> None:
    assert len(out) == ref["overlap_keys"]


def _expect_gaps(out, ref) -> None:
    assert len(out) == ref["gap_keys"]


def _expect_no_current(out, ref) -> None:
    assert len(out) == ref["no_current_keys"]


SQL_EXPECT = {"overlaps": _expect_overlaps, "gaps": _expect_gaps, "no_current": _expect_no_current}
