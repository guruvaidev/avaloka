"""Three regional files with the same four columns under different names.

``file`` tells them apart; the planted mapping is ``TRUTH["mapping"]``. The third
file's revenue is in pence so the unit guard has a planted ten-fold mismatch. No
reference(): embedding-based value matching is a planned primitive.
"""

from __future__ import annotations

import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
TRUTH = {"mapping": {"quantity": ["qty", "quantity", "units_sold"], "order_date": ["date", "order_date", "dt"],
                     "revenue": ["revenue", "sales_value", "amount_gbp"], "sku": ["sku", "product_id", "item"]},
         "files": 3}
_NAMES = [["sku", "date", "qty", "revenue"], ["product_id", "order_date", "quantity", "sales_value"],
          ["item", "dt", "units_sold", "amount_gbp"]]


def generate(seed: int = SEED) -> pd.DataFrame:
    """Long form: one row per (file, row_id, column, value) so three schemas fit one frame."""
    r = rng(seed)
    rows = []
    for f, names in enumerate(_NAMES):
        n = 200
        skus = r.choice([f"SKU{i:03d}" for i in range(40)], n)
        dates = pd.date_range("2026-03-01", periods=n, freq="6h").strftime("%Y-%m-%d")
        qty = r.integers(1, 20, n)
        rev = (qty * r.uniform(5, 50, n)).round(2)
        if f == 2:
            rev = (rev * 100).round(0)          # pence: the planted unit mismatch
        for i in range(n):
            for col, val in zip(names, (skus[i], dates[i], int(qty[i]), float(rev[i]))):
                rows.append((f"region_{f}", i, col, str(val)))
    return pd.DataFrame(rows, columns=["file", "row_id", "column", "value"])


dataset = as_dataset(generate, TRUTH)

#: role -> column, for running the SKILL.md sql steps (avaloka.skills.sqlrun). The generator is a
#: long (file, row_id, column, value) layout, so the target roles bind to its value/column cells.
ROLES = {"measure": "value", "timestamp": "column", "unit_id": "row_id", "dimension": "file"}
SQL_PARAMS: dict = {}
#: The three files share no column name (that is the planted lesson), so exact name matching
#: finds nothing and the embedding match is what the skill waits on.
SQL_MAY_BE_EMPTY = ("name_match",)


def _expect_union(out, ref) -> None:
    assert len(out) == 600 and out["file"].nunique() == 3


SQL_EXPECT = {"union": _expect_union}
