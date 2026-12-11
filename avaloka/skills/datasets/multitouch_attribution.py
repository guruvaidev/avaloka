"""Three thousand converting journeys over four channels, in touch-by-touch rows.

Journeys are drawn from a planted mix in which ``email`` opens most paths and
``search`` closes them, so last-touch hands search three quarters of the credit
while the Shapley value, which pays a channel for what its presence adds to
every coalition, puts email first.
"""

from __future__ import annotations

from itertools import combinations
from math import factorial

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_JOURNEYS = 3000
#: path → share of journeys
MIX = {("email", "search"): 1300, ("email",): 600, ("social", "search"): 400,
       ("display", "email", "search"): 300, ("search",): 250, ("social",): 150}
TRUTH = {"shapley_top": "email", "last_touch_top": "search", "shapley_share_email": 0.45,
         "last_touch_share_search": 0.75}
MAX_EXACT_CHANNELS = 6


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    paths = list(MIX)
    weights = [MIX[p] / sum(MIX.values()) for p in paths]
    rows = []
    t0 = pd.Timestamp("2026-02-01")
    for j in range(1, N_JOURNEYS + 1):
        path = paths[int(r.choice(len(paths), p=weights))]
        ts = t0 + pd.Timedelta(hours=int(r.integers(0, 24 * 60)))
        for step, channel in enumerate(path, 1):
            rows.append((j, step, channel, ts, 1 if step == len(path) else 0))
            ts += pd.Timedelta(hours=int(r.integers(1, 72)))
    return pd.DataFrame(rows, columns=["journey_id", "step", "channel", "touch_time", "converted"])


def reference(df: pd.DataFrame) -> dict:
    conv = df.groupby("journey_id")["converted"].max()
    d = df[df["journey_id"].isin(conv[conv == 1].index)].sort_values(["journey_id", "step"])
    paths = d.groupby("journey_id")["channel"].agg(lambda s: tuple(dict.fromkeys(s)))      # ordered, deduped
    channels = sorted({c for p in paths for c in p})
    assert len(channels) <= MAX_EXACT_CHANNELS, "exact Shapley is for a handful of channels"
    sets = paths.apply(frozenset).value_counts()

    def value(coalition: frozenset) -> int:
        return int(sum(n for s, n in sets.items() if s <= coalition))

    n = len(channels)
    shapley = {}
    for c in channels:
        others = [x for x in channels if x != c]
        total = 0.0
        for k in range(n):
            for sub in combinations(others, k):
                w = factorial(k) * factorial(n - k - 1) / factorial(n)
                total += w * (value(frozenset(sub) | {c}) - value(frozenset(sub)))
        shapley[c] = total
    tot = sum(shapley.values())
    shapley = {c: round(v / tot, 4) for c, v in shapley.items()}
    last = (paths.apply(lambda p: p[-1]).value_counts(normalize=True)).round(4).to_dict()
    linear = {c: 0.0 for c in channels}
    for p in paths:
        for c in p:
            linear[c] += 1 / len(p)
    linear = {c: round(v / len(paths), 4) for c, v in linear.items()}
    return {"conversions": int(len(paths)), "channels": channels, "shapley": shapley, "last_touch": last,
            "linear": linear, "shapley_top": max(shapley, key=shapley.get), "last_touch_top": max(last, key=last.get)}


def check(result: dict) -> None:
    assert result["shapley_top"] == TRUTH["shapley_top"] and result["last_touch_top"] == TRUTH["last_touch_top"], result
    assert abs(result["shapley"]["email"] - TRUTH["shapley_share_email"]) <= 0.05, result["shapley"]
    assert abs(result["last_touch"]["search"] - TRUTH["last_touch_share_search"]) <= 0.05, result["last_touch"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "journey_id", "dimension": "channel", "timestamp": "touch_time", "outcome": "converted"}
SQL_PARAMS: dict = {}


def _expect_paths(out, ref) -> None:
    assert len(out) == ref["conversions"]
    assert out["path"].map(len).min() >= 1


SQL_EXPECT = {"paths": _expect_paths}
