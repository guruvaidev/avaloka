"""One treated region and twenty donors over 36 months; the treated region's
outcome rises ten percent from month 25. No reference: the skill is planned
until ``causal.synthetic_control`` exists."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, months, rng

SEED = 20261129
N_DONORS, N_MONTHS, TREAT_MONTH = 20, 36, 25
TRUTH = {"effect_pct": 10, "treatment_month": 25}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    levels = r.uniform(800, 1600, N_DONORS + 1)
    common = np.cumsum(r.normal(2, 6, N_MONTHS))
    loadings = r.uniform(0.6, 1.4, N_DONORS + 1)
    rows = []
    for m_idx, m in enumerate(months("2024-01-01", N_MONTHS), start=1):
        for i in range(N_DONORS + 1):
            y = levels[i] + loadings[i] * common[m_idx - 1] + r.normal(0, 12)
            treated = i == 0
            if treated and m_idx >= TREAT_MONTH:
                y *= 1 + TRUTH["effect_pct"] / 100
            rows.append((f"R{i:02d}", m, treated, round(y, 1)))
    return pd.DataFrame(rows, columns=["region", "month", "treated", "sales"])


dataset = as_dataset(generate, TRUTH)

ROLES = {"unit_id": "region", "timestamp": "month", "arm": "treated", "measure": "sales"}
SQL_PARAMS: dict = {}


def _expect_panel(out, ref) -> None:
    assert len(out) == len(generate()) and out["treated"].sum() == 36      # one treated region, 36 months


SQL_EXPECT = {"panel": _expect_panel}
