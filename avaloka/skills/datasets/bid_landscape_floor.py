"""Bids on three placements with a hard floor at 1.20.

Below the floor the win probability is 1%, above it 35% (rising with bid); the
step is the planted truth the planned ``adtech.bid_landscape`` primitive must find
per placement.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_BIDS = 4500
TRUTH = {"floor_price": 1.2, "placements": 3}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    bid = np.round(r.uniform(0.4, 3.0, N_BIDS), 2)
    placement = r.choice(["homepage_video", "article_display", "app_native"], N_BIDS)
    p_win = np.where(bid < TRUTH["floor_price"], 0.01, 0.35 + 0.15 * (bid - TRUTH["floor_price"]))
    won = r.uniform(size=N_BIDS) < np.clip(p_win, 0, 0.9)
    t0 = pd.Timestamp("2026-10-01").value
    ts = pd.to_datetime(t0 + r.integers(0, 7 * 86_400, N_BIDS) * 10**9)
    return pd.DataFrame({"bid_cpm": bid, "won": won.astype(int), "placement": placement, "timestamp": ts})


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "bid_cpm", "outcome": "won", "dimension": "placement", "timestamp": "timestamp"}
SQL_PARAMS: dict = {}


def _expect_win_curve(out, _ref) -> None:
    assert out["placement"].nunique() == TRUTH["placements"]
    # the win rate steps up where the band crosses the planted floor
    below = out[out["bin_high"] < TRUTH["floor_price"]]["win_rate"]
    above = out[out["bin_low"] > TRUTH["floor_price"]]["win_rate"]
    assert below.max() < 0.05 < above.min(), (below.max(), above.min())


SQL_EXPECT = {"win_curve": _expect_win_curve}
