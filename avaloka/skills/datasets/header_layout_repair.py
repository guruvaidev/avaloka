"""A raw budget sheet as ``read_excel(header=None)`` would return it.

Rows 0-1 are titles (the second states "GBP thousands"), row 2 is blank, row 3 is
the header, rows 4-17 hold twelve data rows and two subtotal rows (10, 17), row 18 is a note.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from avaloka.io.table_shape import detect_header_rows
from avaloka.units import stated_units

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"header_row": 3, "data_rows": 12, "subtotal_rows": [10, 17], "note_row": 18, "unit": "GBP thousands"}
DEPARTMENTS = ["Sales", "Marketing", "Support", "Engineering", "Finance", "Legal"]
_TRAILER = ("total", "subtotal", "grand total")


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows: list[list] = [
        ["FY2026 Operating Budget", None, None, None, None],
        ["All figures in GBP thousands", None, None, None, None],
        [None, None, None, None, None],
        ["Department", "Cost centre", "Budget", "Actual", "Variance"],
    ]
    half = 0
    for i, dept in enumerate(DEPARTMENTS):
        for cc in ("CC1", "CC2"):
            budget = float(r.integers(200, 900))
            actual = round(budget * float(r.uniform(0.85, 1.15)), 1)
            rows.append([dept, f"{dept[:3].upper()}-{cc}", budget, actual, round(actual - budget, 1)])
            half += 1
        if i == 2:
            rows.append(_subtotal("Subtotal H1", rows[4:]))
    rows.append(_subtotal("Total", [x for x in rows[4:] if not str(x[0]).lower().startswith(_TRAILER)]))
    rows.append(["Note: Q4 actuals are provisional pending the close.", None, None, None, None])
    return pd.DataFrame(rows, columns=[str(i) for i in range(5)])   # positional names, as a header=None read


def _subtotal(label: str, data_rows: list[list]) -> list:
    b = sum(x[2] for x in data_rows)
    a = round(sum(x[3] for x in data_rows), 1)
    return [label, None, b, a, round(a - b, 1)]


def reference(raw: pd.DataFrame) -> dict:
    span = detect_header_rows(raw)
    assert span is not None, "no header found"
    first, last = span
    header = [str(v) for v in raw.iloc[last].tolist()]
    body = raw.iloc[last + 1:]
    body.columns = header
    first_cell = body.iloc[:, 0].astype(str).str.strip().str.lower()
    subtotal_mask = first_cell.str.startswith(_TRAILER)
    filled = body.notna().sum(axis=1)
    note_mask = (filled <= 1) & ~subtotal_mask
    data = body[~subtotal_mask & ~note_mask]
    numeric = [c for c in header if pd.to_numeric(data[c], errors="coerce").notna().all()]
    titles = [(i, str(raw.iat[i, 0])) for i in range(first) if pd.notna(raw.iat[i, 0])]
    units = stated_units(titles, header, numeric)
    stated = units.get("stated", {})
    totals_ok = abs(float(body.loc[subtotal_mask & first_cell.eq("total"), "Budget"].iloc[0])
                    - float(pd.to_numeric(data["Budget"]).sum())) < 0.01
    return {"header_row": int(first), "data_rows": int(len(data)),
            "subtotal_rows": [int(i) for i in body.index[subtotal_mask]],
            "note_row": int(body.index[note_mask][0]) if note_mask.any() else None,
            "unit": " ".join(str(stated[k]) for k in ("currency", "scale_word") if k in stated),
            "unit_source_row": stated.get("source", {}).get("sheet_row"),
            "columns": header, "unnamed": [c for c in header if c.startswith("Unnamed") or c == "None"],
            "totals_reconcile": bool(totals_ok)}


def check(result: dict) -> None:
    for k in ("header_row", "data_rows", "subtotal_rows", "note_row", "unit"):
        assert result[k] == TRUTH[k], (k, result[k])
    assert result["unit_source_row"] == 1 and not result["unnamed"] and result["totals_reconcile"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun). The raw canvas's
#: positional columns are named by position; the first holds the labels, the third the budget.
ROLES = {"text": "0", "measure": "2"}
SQL_PARAMS = {"header_row": 3}


def _expect_trailer(out, ref) -> None:
    assert sorted(int(x) for x in out["row_index"]) == sorted(ref["subtotal_rows"] + [ref["note_row"]])


SQL_EXPECT = {"trailer_rows": _expect_trailer}
