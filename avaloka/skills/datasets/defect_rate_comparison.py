"""Five plants' inspection records; one plant at 4.5% defects, the rest at 2%.

The odd plant is P3. With 1,500–3,000 inspected units per plant the four
comparisons involving P3 survive Holm correction and no others do.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from statsmodels.stats.multitest import multipletests
from statsmodels.stats.proportion import proportion_confint, proportions_chisquare, proportions_ztest

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"odd_plant": "P3", "odd_rate": 0.045, "base_rate": 0.02, "significant_pairs": 4}
PLANTS = ["P1", "P2", "P3", "P4", "P5"]
SIZES = [2400, 1500, 2100, 3000, 1800]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    frames = []
    for plant, n in zip(PLANTS, SIZES):
        rate = TRUTH["odd_rate"] if plant == TRUTH["odd_plant"] else TRUTH["base_rate"]
        frames.append(pd.DataFrame({"plant": plant, "inspection_date": pd.Timestamp("2026-07-01")
                                    + pd.to_timedelta(r.integers(0, 90, n), unit="D"),
                                    "defect": (r.random(n) < rate).astype(int)}))
    df = pd.concat(frames, ignore_index=True)
    df.insert(0, "unit_id", np.arange(1, len(df) + 1))
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    g = df.groupby("plant")["defect"].agg(n="count", defects="sum")
    g["rate"] = g["defects"] / g["n"]
    lo, hi = proportion_confint(g["defects"], g["n"], alpha=0.05, method="wilson")
    g["lo"], g["hi"] = lo, hi
    testable = g[(g["n"] >= 100) & (g["defects"] >= 5)]
    chi2, omnibus_p, _ = proportions_chisquare(testable["defects"].to_numpy(), testable["n"].to_numpy())
    pairs = []
    if omnibus_p < 0.05:
        best = testable["rate"].idxmin()
        for plant, row in testable.drop(index=best).iterrows():
            _, p = proportions_ztest([row["defects"], testable.loc[best, "defects"]],
                                     [row["n"], testable.loc[best, "n"]])
            pairs.append((plant, best, p))
        # every remaining pair as well, so the count of significant pairs is over all of them
        others = [p for p in testable.index if p != best]
        for i, a in enumerate(others):
            for b in others[i + 1:]:
                _, p = proportions_ztest([testable.loc[a, "defects"], testable.loc[b, "defects"]],
                                        [testable.loc[a, "n"], testable.loc[b, "n"]])
                pairs.append((a, b, p))
    adjusted = multipletests([p for _, _, p in pairs], method="holm")[1] if pairs else []
    significant = [(a, b) for (a, b, _), q in zip(pairs, adjusted) if q < 0.05]
    worst = g["rate"].idxmax()
    return {"odd_plant": str(worst), "odd_rate": float(g.loc[worst, "rate"]),
            "odd_interval": [float(g.loc[worst, "lo"]), float(g.loc[worst, "hi"])],
            "omnibus_p": float(omnibus_p), "significant_pairs": len(significant),
            "pairs_involving_odd": sum(worst in pair for pair in significant), "correction": "holm",
            "rates": g["rate"].round(4).to_dict()}


def check(result: dict) -> None:
    assert result["odd_plant"] == TRUTH["odd_plant"] and result["omnibus_p"] < 0.001, result
    lo, hi = result["odd_interval"]
    assert lo <= TRUTH["odd_rate"] <= hi, result
    assert result["significant_pairs"] == TRUTH["significant_pairs"] == result["pairs_involving_odd"], result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"outcome": "defect", "dimension": "plant", "timestamp": "inspection_date"}
SQL_PARAMS: dict = {}


def _expect_rates(out, ref) -> None:
    worst = out.iloc[-1]                     # ordered by defect_rate ascending
    assert worst["plant"] == ref["odd_plant"] and abs(float(worst["defect_rate"]) - ref["odd_rate"]) <= 1e-9
    assert len(out) == len(ref["rates"])


SQL_EXPECT = {"rates": _expect_rates}
