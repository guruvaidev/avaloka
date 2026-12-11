"""A randomised experiment where the treatment does nothing for segment A and
adds eight for segment B. No reference: the skill is planned until
``causal.uplift_forest`` exists; the average effect alone would hide the split."""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N = 4000
TRUTH = {"segment_a_effect": 0, "segment_b_effect": 8}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    segment = r.choice(["A", "B"], N)
    arm = r.choice(["control", "treatment"], N)
    tenure = r.integers(1, 60, N)
    effect = np.where(segment == "B", TRUTH["segment_b_effect"], TRUTH["segment_a_effect"])
    outcome = 50 + 0.1 * tenure + effect * (arm == "treatment") + r.normal(0, 10, N)
    return pd.DataFrame({"user_id": np.arange(1, N + 1), "segment": segment, "arm": arm,
                         "tenure_months": tenure, "spend": np.round(outcome, 2)})


dataset = as_dataset(generate, TRUTH)
