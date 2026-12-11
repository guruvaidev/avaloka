"""Two years of weekly spend on three channels and the revenue they drove.

Each channel's spend is carried forward with a planted geometric adstock decay
and saturates with a Hill curve before it adds to revenue; a weekly seasonal
cycle and noise sit on top. The planted ROI order and decay rates are what the
marketing-mix skill must recover once ``mmm.adstock_saturation`` exists.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
WEEKS = 104
CHANNELS = ["tv", "search", "social"]
DECAY = {"tv": 0.6, "search": 0.2, "social": 0.4}
SATURATION_HALF = {"tv": 60_000.0, "search": 25_000.0, "social": 20_000.0}
MAX_RESPONSE = {"tv": 90_000.0, "search": 110_000.0, "social": 30_000.0}
TRUTH = {"channels": CHANNELS, "roi_order": ["search", "tv", "social"], "decay": [0.6, 0.2, 0.4]}


def _adstock(spend: np.ndarray, decay: float) -> np.ndarray:
    out = np.zeros_like(spend, dtype=float)
    carry = 0.0
    for i, s in enumerate(spend):
        carry = s + decay * carry
        out[i] = carry
    return out


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    weeks = pd.date_range("2024-07-01", periods=WEEKS, freq="W-MON")
    spend = {"tv": r.gamma(4, 12_000, WEEKS), "search": r.gamma(6, 4_000, WEEKS), "social": r.gamma(5, 3_000, WEEKS)}
    spend["tv"][r.random(WEEKS) < 0.25] = 0.0                  # tv is bought in bursts
    season = 1 + 0.12 * np.sin(2 * np.pi * np.arange(WEEKS) / 52)
    revenue = 400_000.0 * season
    for c in CHANNELS:
        a = _adstock(spend[c], DECAY[c])
        revenue += MAX_RESPONSE[c] * a / (a + SATURATION_HALF[c])
    revenue += r.normal(0, 12_000, WEEKS)
    df = pd.DataFrame({"week": weeks, **{f"spend_{c}": np.round(spend[c], 2) for c in CHANNELS},
                       "revenue": np.round(revenue, 2)})
    return df


dataset = as_dataset(generate, TRUTH)
