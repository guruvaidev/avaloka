"""An object-storage listing: 60 daily partitions, one full of small files and one
holding several times the median bytes.

The skill is planned (the listing primitive does not exist), so this module has a
generator and a truth but no reference.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_DAYS = 60
MIB = 1024 * 1024
TRUTH = {"small_file_partition": "dt=2026-03-14", "small_file_share_in_partition": 0.95,
         "skewed_partition": "dt=2026-02-28", "skew_ratio_min": 4.0}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for day in pd.date_range("2026-01-20", periods=N_DAYS, freq="D"):
        part = f"dt={day.date()}"
        if part == TRUTH["small_file_partition"]:
            sizes = np.concatenate([r.integers(1 * MIB, 4 * MIB, 190), r.integers(64 * MIB, 128 * MIB, 10)])
        elif part == TRUTH["skewed_partition"]:
            sizes = r.integers(96 * MIB, 128 * MIB, 40)
        else:
            sizes = r.integers(48 * MIB, 128 * MIB, 8)
        for i, b in enumerate(sizes):
            rows.append((f"s3://lake/events/{part}/part-{i:05d}.parquet", int(b), part,
                         day + pd.Timedelta(hours=int(r.integers(1, 6)))))
    return pd.DataFrame(rows, columns=["path", "bytes", "partition", "modified"])


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"key": "path", "measure": "bytes", "dimension": "partition", "timestamp": "modified"}
SQL_PARAMS: dict = {}


def _expect_layout(out, ref) -> None:
    by = out.set_index("partition")
    assert by.loc[TRUTH["small_file_partition"], "small_file_share"] >= TRUTH["small_file_share_in_partition"] - 1e-9
    assert by.loc[TRUTH["skewed_partition"], "skew_vs_median_partition"] >= TRUTH["skew_ratio_min"]


SQL_EXPECT = {"layout": _expect_layout}
