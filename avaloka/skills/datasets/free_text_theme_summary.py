"""Five hundred survey comments from five templated themes with planted shares.

Pricing is the largest theme at 30% of the 500 comments; the others are 25/20/15/10
(support, speed, features, onboarding). Twenty-five non-pricing comments are replaced
by "None"/"N/A"/empty so the no-comment category has rows, and pricing's share stays
exactly 0.30.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N = 500
TRUTH = {"n_themes": 5, "top_theme": "pricing", "top_theme_share": 0.3}
THEMES = {
    "pricing": (0.30, ["Too expensive for what we get", "The price went up {n}% without notice",
                       "Cheaper alternatives exist", "Billing tiers are confusing and costly"]),
    "support": (0.25, ["Support took {n} days to answer", "Great support team, very responsive",
                       "Chat support could not solve my issue", "Ticket {n} is still open"]),
    "speed": (0.20, ["Reports take {n} minutes to load", "The app is fast and smooth",
                     "Exports time out on large files", "Dashboard is slow in the morning"]),
    "features": (0.15, ["Missing a scheduling feature", "Love the new charts", "Need an API for {n}",
                        "Would like dark mode"]),
    "onboarding": (0.10, ["Setup took {n} hours longer than promised", "Docs were clear, onboarding easy",
                          "Hard to connect our database at first", "The tutorial skipped step {n}"]),
}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for theme, (share, templates) in THEMES.items():
        for _ in range(int(round(share * N))):
            t = templates[r.integers(len(templates))]
            rows.append((t.format(n=int(r.integers(2, 60))), theme))
    df = pd.DataFrame(rows, columns=["comment", "true_theme"])
    none_idx = r.choice(df.index[df["true_theme"] != "pricing"], 25, replace=False)
    df.loc[none_idx, "comment"] = r.choice(["None", "N/A", ""], 25)
    df.loc[none_idx, "true_theme"] = "no_comment"
    df.insert(0, "response_id", np.arange(1, len(df) + 1))
    df["nps_score"] = np.where(df["true_theme"].isin(["pricing", "speed"]), r.integers(0, 7, len(df)),
                               r.integers(5, 11, len(df)))
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


dataset = as_dataset(generate, TRUTH)

#: role -> column; ``dimension`` is the planted theme, standing in for the theme the semantic step assigns.
ROLES = {"text": "comment", "measure": "nps_score", "dimension": "true_theme"}
SQL_PARAMS: dict = {}


def _expect_counts(out, ref) -> None:
    top = out.iloc[0]
    assert top["theme"] == TRUTH["top_theme"] and abs(top["share"] - TRUTH["top_theme_share"]) < 0.02


SQL_EXPECT = {"counts": _expect_counts}
