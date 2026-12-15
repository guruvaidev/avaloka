"""Six hundred bond positions across four books; a 5 × 4 shock grid.

Durations and spread durations are positive, so the worst cell is the +300 bp /
+200 bp corner. The grid is computed in three lanes (position shards) and merged;
the merged grid equals the single-pass grid, which is what the parity check proves.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"worst_rate_bp": 300, "worst_spread_bp": 200, "lanes": 3, "merge_parity": True}
RATE_BP = [-100, 0, 100, 200, 300]
SPREAD_BP = [0, 50, 100, 200]
N_POSITIONS = 600


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    duration = np.round(r.uniform(0.5, 12.0, N_POSITIONS), 3)
    return pd.DataFrame({"position_id": [f"POS{i:04d}" for i in range(N_POSITIONS)],
                         "book": np.array(["rates", "credit_ig", "credit_hy", "treasury"])[r.integers(0, 4, N_POSITIONS)],
                         "notional": np.round(r.lognormal(15.0, 0.6, N_POSITIONS), 2),
                         "duration": duration, "convexity": np.round(duration ** 2 * r.uniform(0.9, 1.3, N_POSITIONS), 3),
                         "spread_duration": np.round(duration * r.uniform(0.6, 1.0, N_POSITIONS), 3), "currency": "USD"})


def _grid(df: pd.DataFrame) -> pd.DataFrame:
    cells = []
    for rb in RATE_BP:
        dy = rb / 10_000
        for sb in SPREAD_BP:
            ds = sb / 10_000
            pnl = -df["notional"] * (df["duration"] * dy - 0.5 * df["convexity"] * dy ** 2) - df["notional"] * df["spread_duration"] * ds
            cells.append((rb, sb, float(pnl.sum())))
    return pd.DataFrame(cells, columns=["rate_bp", "spread_bp", "pnl"]).set_index(["rate_bp", "spread_bp"])


def reference(df: pd.DataFrame, lanes: int = TRUTH["lanes"]) -> dict:
    assert df["currency"].nunique() == 1
    usable = df.dropna(subset=["duration"])
    single = _grid(usable)
    shuffled = usable.sample(frac=1.0, random_state=0)
    shards = [shuffled.iloc[i::lanes] for i in range(lanes)]
    merged = sum(_grid(s)["pnl"] for s in shards)
    parity = bool(np.allclose(merged.to_numpy(), single["pnl"].to_numpy(), atol=1e-6 * usable["notional"].sum()))
    worst = single["pnl"].idxmin()
    return {"worst_rate_bp": int(worst[0]), "worst_spread_bp": int(worst[1]), "worst_pnl": float(single["pnl"].min()),
            "lanes": lanes, "merge_parity": parity, "excluded_positions": int(len(df) - len(usable)),
            "grid": {f"{k[0]}/{k[1]}": float(v) for k, v in single["pnl"].items()}}


def check(result: dict) -> None:
    assert result["worst_rate_bp"] == TRUTH["worst_rate_bp"] and result["worst_spread_bp"] == TRUTH["worst_spread_bp"], result
    assert result["merge_parity"] is TRUTH["merge_parity"] and result["lanes"] == TRUTH["lanes"], result
    assert result["worst_pnl"] < 0, result


dataset = as_dataset(generate, TRUTH)


#: role -> column for running the SKILL.md sql steps (avaloka.skills.sqlrun); ``measure`` is many:
#: notional binds the placeholder; duration, convexity and spread_duration are named.
ROLES = {"unit_id": "position_id", "measure": "notional", "dimension": "book"}
SQL_PARAMS = {"lanes": TRUTH["lanes"]}


def _expect_merge(out, ref) -> None:
    worst = out.iloc[0]
    assert (int(worst["rate_bp"]), int(worst["spread_bp"])) == (ref["worst_rate_bp"], ref["worst_spread_bp"])
    assert abs(float(worst["pnl"]) - ref["worst_pnl"]) <= 1e-6 * abs(ref["worst_pnl"])


def _expect_parity(out, ref) -> None:
    assert bool(out["parity"].iloc[0]) is ref["merge_parity"]


def _expect_revalue(out, ref) -> None:
    assert out["lane"].nunique() == TRUTH["lanes"]


SQL_EXPECT = {"merge": _expect_merge, "parity": _expect_parity, "revalue": _expect_revalue}
