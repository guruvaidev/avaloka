"""Three thousand users; a heavy tail of exposures.

Half the users see 1–2 impressions, the other half 3 or more; a 5% head is
planted to absorb ~40% of all impressions so the beyond-cap share (cap 10) is
exactly ``TRUTH["beyond_cap_share"]`` by construction. A hundred exact-duplicate
rows are planted so de-duplication matters.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_USERS, CAP = 3000, 10
TRUTH = {"reach": 3000, "beyond_cap_share": 0.3, "reach_3plus_share": 0.5}


def _frequencies(r: np.random.Generator) -> np.ndarray:
    freq = np.empty(N_USERS, dtype=int)
    half = N_USERS // 2
    freq[:half] = r.integers(1, 3, half)                       # 1 or 2: the "under 3" half
    freq[half:] = r.integers(3, 8, N_USERS - half)              # 3..7: the 3+ half
    # a 5% head absorbs most delivery: push 150 users over the cap, then scale their
    # excess so exactly 30% of all impressions sit beyond the cap
    head = np.arange(half, half + 150)
    base_total = freq.sum() - freq[head].sum() + CAP * len(head)    # with the head at the cap
    excess_total = round(TRUTH["beyond_cap_share"] / (1 - TRUTH["beyond_cap_share"]) * base_total)
    excess = np.full(len(head), excess_total // len(head))
    excess[: excess_total % len(head)] += 1
    freq[head] = CAP + excess
    return freq


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    freq = _frequencies(r)
    users = np.repeat(np.arange(1, N_USERS + 1), freq)
    t0 = pd.Timestamp("2026-10-01").value
    times = t0 + r.integers(0, 30 * 86_400, len(users)) * 10**9
    placement = r.choice(["video", "display", "native"], len(users))
    df = pd.DataFrame({"user_id": users, "timestamp": pd.to_datetime(times), "placement": placement})
    dup = df.sample(100, random_state=seed)                      # exact duplicates
    return pd.concat([df, dup]).sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame, cap: int = CAP) -> dict:
    d = df.drop_duplicates()
    duplicates = len(df) - len(d)
    freq = d.groupby("user_id").size()
    total = int(freq.sum())
    beyond = int((freq[freq > cap] - cap).sum())
    p50, p90, p99 = (float(x) for x in np.percentile(freq, [50, 90, 99]))
    return {"reach": int(len(freq)), "impressions": total, "duplicates_collapsed": duplicates,
            "beyond_cap_share": beyond / total, "reach_3plus_share": float((freq >= 3).mean()),
            "median": p50, "p90": p90, "p99": p99}


def check(result: dict) -> None:
    assert result["reach"] == TRUTH["reach"], result
    assert abs(result["beyond_cap_share"] - TRUTH["beyond_cap_share"]) <= 0.02, result
    assert abs(result["reach_3plus_share"] - TRUTH["reach_3plus_share"]) <= 0.01, result
    assert result["duplicates_collapsed"] == 100 and result["p99"] > result["median"] * 3, result


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "user_id", "timestamp": "timestamp", "dimension": "placement"}
SQL_PARAMS = {"cap": CAP}


def _expect_beyond_cap(out, ref) -> None:
    row = out.iloc[0]
    assert int(row["reach"]) == ref["reach"] and int(row["impressions"]) == ref["impressions"]
    assert abs(row["beyond_cap_share"] - ref["beyond_cap_share"]) < 1e-6
    assert abs(row["reach_3plus_share"] - ref["reach_3plus_share"]) < 1e-6


SQL_EXPECT = {"beyond_cap": _expect_beyond_cap}
