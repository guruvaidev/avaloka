"""Two supplier files, 120 shared entities spelled differently, 30 and 20 singletons.

File B spells the shared entities with a legal suffix, a dropped letter or a
different case; ``true_id`` on both sides is the planted mapping. No reference():
the blocking and fuzzy-scoring primitives are planned.
"""

from __future__ import annotations

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"true_matches": 120, "file_a_rows": 150, "file_b_rows": 140}
_WORDS = ["Acme", "Globex", "Initech", "Umbrella", "Hooli", "Stark", "Wayne", "Wonka", "Tyrell", "Cyberdyne",
          "Soylent", "Vandelay", "Dunder", "Pied", "Massive", "Gringotts", "Oscorp", "Prestige", "Sirius", "Monarch"]
_SUFFIX = ["Logistics", "Holdings", "Supplies", "Industries", "Partners", "Services", "Foods", "Metals", "Glass"]


def generate(seed: int = SEED) -> pd.DataFrame:
    """Both files in one frame, told apart by ``file``; ``true_id`` is the planted link."""
    r = rng(seed)
    names = [f"{w} {s}" for w in _WORDS for s in _SUFFIX]
    r.shuffle(names)
    a_names = names[:150]
    b_names = []
    for i, n in enumerate(a_names[:120]):
        k = i % 3
        b_names.append(n + " Ltd" if k == 0 else n.upper() if k == 1 else n[:1] + n[2:])
    b_names += names[150:170]
    post = r.choice([f"LS{i}" for i in range(1, 9)], 300)
    a = pd.DataFrame({"file": "A", "supplier_id": [f"A{i:03d}" for i in range(150)], "name": a_names,
                      "postcode": post[:150], "true_id": list(range(150))})
    b = pd.DataFrame({"file": "B", "supplier_id": [f"B{i:03d}" for i in range(140)], "name": b_names,
                      "postcode": list(post[:120]) + list(post[150:170]),
                      "true_id": list(range(120)) + list(range(150, 170))})
    return pd.concat([a, b], ignore_index=True)


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"unit_id": "supplier_id", "text": "name", "dimension": "postcode"}
SQL_PARAMS: dict = {}


def _expect_cluster(out, ref) -> None:
    # exact matches on the normalised name recover part of the planted 120, never more
    assert 0 < len(out) <= TRUTH["file_a_rows"] + TRUTH["file_b_rows"]
    assert out["entity_id"].nunique() < len(out)


SQL_EXPECT = {"cluster": _expect_cluster}
