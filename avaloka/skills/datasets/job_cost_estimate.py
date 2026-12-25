"""Fifty past runs with a planted linear cost model.

Wall seconds = 4.0 per million rows (the same slope in every lane) plus a lane
intercept; bytes carry no extra cost once rows are in the model. The batch lane
has the widest residual spread (queueing), so it is the lane with the worst
variance. Model calls are a step count, independent of size.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_RUNS = 50
TRUTH = {"seconds_per_million_rows": 4.0, "bytes_coefficient": 0.0, "worst_variance_lane": "batch"}
INTERCEPT = {"online": 2.0, "sampled_online": 8.0, "batch": 45.0}
NOISE_SD = {"online": 0.5, "sampled_online": 2.0, "batch": 20.0}
ROW_RANGE = {"online": (1_000, 100_000), "sampled_online": (100_000, 5_000_000), "batch": (5_000_000, 60_000_000)}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    lanes = np.array(["online"] * 20 + ["sampled_online"] * 18 + ["batch"] * 12)
    rows = []
    for i, lane in enumerate(lanes, 1):
        n = int(r.integers(*ROW_RANGE[lane]))
        nbytes = int(n * r.uniform(40, 120))                      # bytes per row varies, no cost of its own
        seconds = INTERCEPT[lane] + TRUTH["seconds_per_million_rows"] * n / 1e6 + r.normal(0, NOISE_SD[lane])
        rows.append((f"run_{i:03d}", pd.Timestamp("2026-10-01") + pd.Timedelta(hours=int(r.integers(0, 720))),
                     lane, n, nbytes, round(max(0.5, seconds), 2), int(r.integers(3, 9)), r.choice(["trend", "segment", "regress", "profile"])))
    df = pd.DataFrame(rows, columns=["run_id", "started_at", "lane", "rows", "bytes", "wall_seconds", "model_calls",
                                     "recipe_id"])
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "wall_seconds", "dimension": "lane", "unit_id": "run_id", "timestamp": "started_at"}
SQL_PARAMS: dict = {}


def _expect_reconcile(out, ref) -> None:
    assert (out["miss_share"] > 0.25).all() and set(out["lane"]) <= {"online", "sampled_online", "batch"}


SQL_EXPECT = {"reconcile": _expect_reconcile}
