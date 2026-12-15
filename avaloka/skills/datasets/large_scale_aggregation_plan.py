"""Thirty candidate datasets with rows, bytes, a partition layout and a filter.

Each row is a dataset a question could run on; the planted lane is the one the
``avaloka.workload`` thresholds give after pruning (nine datasets have a filter that
hits their partition key and are cut to a tenth of their size). The lane counts are
the planted truth for the planned ``compute.cost_model`` primitive.
"""

from __future__ import annotations

import pandas as pd

from avaloka.workload import ONLINE_MAX_BYTES, ONLINE_MAX_ROWS, SAMPLED_MAX_BYTES, SAMPLED_MAX_ROWS

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"lane_counts": {"online": 10, "sampled_online": 12, "batch": 8}, "pruned_count": 9}
PRUNE_FACTOR = 0.1


def _lane(rows: int, nbytes: int) -> str:
    if rows <= ONLINE_MAX_ROWS and nbytes <= ONLINE_MAX_BYTES:
        return "online"
    if rows <= SAMPLED_MAX_ROWS and nbytes <= SAMPLED_MAX_BYTES:
        return "sampled_online"
    return "batch"


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    # (rows, bytes) drawn so that, after pruning where it applies, the lane counts are 10/12/8
    specs = (
        [(int(r.integers(5_000, 90_000)), int(r.integers(1, 40)) * 1024**2, False) for _ in range(7)]
        + [(int(r.integers(300_000, 900_000)), int(r.integers(60, 400)) * 1024**2, True) for _ in range(3)]   # pruned → online
        + [(int(r.integers(200_000, 4_000_000)), int(r.integers(60, 900)) * 1024**2, False) for _ in range(8)]
        + [(int(r.integers(8_000_000, 40_000_000)), int(r.integers(2, 9)) * 1024**3, True) for _ in range(4)]  # pruned → sampled
        + [(int(r.integers(6_000_000, 60_000_000)), int(r.integers(2, 20)) * 1024**3, False) for _ in range(6)]
        + [(int(r.integers(80_000_000, 200_000_000)), int(r.integers(30, 60)) * 1024**3, True) for _ in range(2)]  # pruned → batch
    )
    rows = []
    for i, (n, b, pruned) in enumerate(specs, 1):
        key = r.choice(["dt", "region", "country"]) if (pruned or r.uniform() < 0.3) else None
        eff_rows, eff_bytes = (int(n * PRUNE_FACTOR), int(b * PRUNE_FACTOR)) if pruned else (n, b)
        rows.append((f"ds_{i:02d}", n, b, key, pruned, r.choice(["sum", "count", "mean", "median", "distinct"]),
                     _lane(eff_rows, eff_bytes)))
    df = pd.DataFrame(rows, columns=["dataset", "rows", "bytes", "partitioned_by", "filter_on_partition",
                                     "aggregate", "true_lane"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "rows", "key": "partitioned_by", "dimension": "aggregate"}
SQL_PARAMS: dict = {}


def _expect_prune(out, ref) -> None:
    assert int((out["pruned_rows"] < out["rows"]).sum()) == TRUTH["pruned_count"]


SQL_EXPECT = {"prune": _expect_prune}
