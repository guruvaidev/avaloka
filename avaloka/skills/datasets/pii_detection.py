"""A patient visits export with three direct identifiers and three clean columns.

``email``, ``phone`` and ``card_number`` (16 digits, Luhn-valid) are planted so the
value patterns find them; ``notes`` is free text without identifiers, and
``visit_count`` / ``charge`` are numeric, so neither may be flagged.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from avaloka.pii import PIIKind, apply_deidentification, scan_dataframe

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"direct_columns": {"email": "email", "phone": "phone", "card_number": "credit_card"},
         "clean_columns": ["notes", "visit_count", "charge"]}
_NOTES = ["follow-up booked", "no further action", "referred to physio", "bloods repeated",
          "advised rest", "prescription renewed", "awaiting imaging", "discharged"]


def _luhn_complete(prefix15: str) -> str:
    digits = [int(d) for d in prefix15]
    total = 0
    for i, d in enumerate(reversed(digits)):
        if i % 2 == 0:                      # positions that double once the check digit is appended
            d *= 2
            d = d - 9 if d > 9 else d
        total += d
    return prefix15 + str((10 - total % 10) % 10)


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    n = 600
    first = r.choice(["ana", "ben", "chloe", "dev", "emma", "farid", "gita", "hugo"], n)
    cards = ["".join(str(x) for x in r.integers(0, 10, 15)) for _ in range(n)]
    return pd.DataFrame({
        "patient_id": np.arange(70000, 70000 + n),
        "email": [f"{f}.{i}@example.org" for f, i in zip(first, r.integers(10, 999, n))],
        "phone": [f"+44 7{r.integers(100, 999)} {r.integers(100000, 999999)}" for _ in range(n)],
        "card_number": [_luhn_complete(c) for c in cards],
        "notes": r.choice(_NOTES, n),
        "visit_count": r.integers(1, 12, n),
        "charge": np.round(r.gamma(3.0, 80.0, n), 2),
    })


def reference(df: pd.DataFrame) -> dict:
    report = scan_dataframe(df)
    kinds = {f.column: f.kind.value for f in report.findings if f.kind is not PIIKind.NONE}
    direct = {f.column: f.kind.value for f in report.direct_identifiers}
    out = apply_deidentification(df, report, key=b"fixture-key-not-a-secret")
    changed = [c for c in df.columns if not df[c].equals(out[c])]
    return {"kinds": kinds, "direct": direct, "changed_columns": sorted(changed),
            "card_tail_kept": bool(out["card_number"].astype(str).str[-4:].equals(df["card_number"].str[-4:])),
            "untouched": sorted(c for c in df.columns if c not in changed)}


def check(result: dict) -> None:
    assert result["direct"] == TRUTH["direct_columns"], result
    for c in TRUTH["clean_columns"]:
        assert c not in result["kinds"], (c, result)
    assert set(TRUTH["direct_columns"]) <= set(result["changed_columns"]), result
    assert set(TRUTH["clean_columns"]) <= set(result["untouched"]), result
    assert result["card_tail_kept"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun). The frame has no
#: date of birth or postcode, so the residual check runs on the one categorical quasi-identifier.
ROLES = {"unit_id": "patient_id", "text": "email", "dimension": "notes"}
SQL_PARAMS: dict = {}


def _expect_residual(out, ref) -> None:
    assert float(out["share_unique_on_quasi_identifiers"].iloc[0]) == 0.0      # eight repeated note values


SQL_EXPECT = {"residual": _expect_residual}
