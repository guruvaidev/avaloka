"""A vendor master with six exact-duplicate pairs and eight near-duplicate pairs.

Exact pairs differ only in case, spacing or punctuation (the normalised key is
equal); near pairs carry one small typo (a dropped or swapped letter) so only the
ratio test finds them. The remaining names are distinct enough that at most two
unplanted pairs clear the 0.9 threshold.
"""

from __future__ import annotations

import re
from difflib import SequenceMatcher
from itertools import combinations

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"exact_pairs": 6, "near_pairs": 8}
RATIO = 0.9
_WORDS = ["Acme", "Globex", "Initech", "Umbrella", "Hooli", "Stark", "Wayne", "Wonka", "Tyrell", "Cyberdyne",
          "Soylent", "Vandelay", "Dunder", "Pied", "Massive", "Gringotts", "Oscorp", "Prestige", "Sirius", "Monarch"]
_SUFFIX = ["Logistics", "Holdings", "Supplies", "Industries", "Partners", "Services", "Foods", "Metals"]


def _norm(v: str) -> str:
    return re.sub(r"[^a-z0-9]", "", v.lower())


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    base = [f"{w} {s}" for w in _WORDS for s in _SUFFIX]      # 160 distinct names
    r.shuffle(base)
    names = list(base)
    # six exact-variant pairs: case / spacing / punctuation
    variants = [lambda s: s.upper(), lambda s: s.lower(), lambda s: s.replace(" ", "  "),
                lambda s: s + ".", lambda s: s.replace(" ", " - "), lambda s: " " + s + " "]
    for i, f in enumerate(variants):
        names.append(f(base[i]))
    # eight near pairs: one dropped letter in the first word
    for i in range(6, 14):
        w, s = base[i].split(" ", 1)
        names.append(w[:2] + w[3:] + " " + s)
    df = pd.DataFrame({"vendor_id": range(1, len(names) + 1), "vendor_name": names,
                       "city": r.choice(["Leeds", "York", "Hull", "Bath"], len(names)),
                       "amount": r.integers(100, 5000, len(names))})
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    d = df.assign(key=df["vendor_name"].map(_norm))
    exact_groups = d.groupby("key")["vendor_id"].apply(list)
    exact = [sorted(g) for g in exact_groups if len(g) > 1]
    exact_ids = {i for g in exact for i in g}
    near, blocks = [], {}
    for k, g in d[~d["vendor_id"].isin(exact_ids)].groupby(d["key"].str[0]):
        blocks[k] = len(g)
        for a, b in combinations(g.itertuples(index=False), 2):
            ratio = SequenceMatcher(None, a.key, b.key).ratio()
            if ratio >= RATIO:
                near.append((min(a.vendor_id, b.vendor_id), max(a.vendor_id, b.vendor_id), round(ratio, 3)))
    return {"exact_pairs": sum(len(g) - 1 for g in exact), "near_pairs": len(near), "near": near,
            "blocks": blocks, "threshold": RATIO}


def check(result: dict) -> None:
    assert result["exact_pairs"] == TRUTH["exact_pairs"], result
    assert TRUTH["near_pairs"] <= result["near_pairs"] <= TRUTH["near_pairs"] + 2, result
    assert max(result["blocks"].values()) < 60, "blocking must keep pair counts small"


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "vendor_id", "text": "vendor_name", "dimension": "city", "measure": "amount"}
SQL_PARAMS: dict = {}


def _expect_exact(out, ref) -> None:
    assert len(out) == ref["exact_pairs"]


SQL_EXPECT = {"exact": _expect_exact}
