"""Nine hundred short ticket texts from four templated classes.

Class counts are planted at 300/250/200/150 (billing, login, bug, feature); each
text is a template filled with a few variable tokens so the classes are separable
but not by one keyword alone. Twenty rows are literal "N/A" so the category guard
has rows to count.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"class_counts": [300, 250, 200, 150], "n_classes": 4}
CLASSES = ["billing", "login", "bug", "feature_request"]
TEMPLATES = {
    "billing": ["I was charged {n} twice this month", "Invoice {n} shows the wrong amount",
                "Refund for order {n} has not arrived", "Why did my plan price change to {n}"],
    "login": ["Cannot sign in since {n} days", "Password reset link {n} expired",
              "Two-factor code never arrives on device {n}", "Locked out after {n} attempts"],
    "bug": ["Export to CSV fails with error {n}", "Dashboard chart {n} renders blank",
            "Report {n} crashes when I filter by date", "Notification {n} fires twice"],
    "feature_request": ["Please add a dark mode option {n}", "Could you support bulk upload of {n} files",
                        "It would help to schedule report {n} weekly", "Add an API endpoint for {n}"],
}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for cls, n in zip(CLASSES, TRUTH["class_counts"]):
        for _ in range(n):
            t = TEMPLATES[cls][r.integers(len(TEMPLATES[cls]))]
            rows.append((t.format(n=int(r.integers(10, 9999))), cls))
    df = pd.DataFrame(rows, columns=["ticket_text", "true_class"])
    df.loc[r.choice(len(df), 20, replace=False), "ticket_text"] = "N/A"
    df.insert(0, "ticket_id", np.arange(1, len(df) + 1))
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


dataset = as_dataset(generate, TRUTH)

#: role -> column; ``dimension`` is the planted class, standing in for the label the semantic step assigns.
ROLES = {"text": "ticket_text", "unit_id": "ticket_id", "dimension": "true_class"}
SQL_PARAMS = {"holdout": 100}


def _expect_counts(out, ref) -> None:
    assert out["rows"].tolist() == TRUTH["class_counts"]


def _expect_agreement(out, ref) -> None:
    assert int(out["labelled"].iloc[0]) == SQL_PARAMS["holdout"]


SQL_EXPECT = {"counts": _expect_counts, "agreement": _expect_agreement}
