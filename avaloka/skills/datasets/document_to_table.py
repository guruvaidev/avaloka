"""Sixty invoice-like text blobs with a vendor, a date and a total embedded.

The totals are fixed so their sum is ``TRUTH["total_sum"]``; the vendor and date
appear in two different phrasings so extraction cannot rely on one layout. The
hidden columns ``true_*`` hold the planted values for the planned
``semantic.extract_table`` primitive to be scored against.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_DOCS = 60
TRUTH = {"rows": 60, "columns": ["vendor", "date", "total"], "total_sum": 183366.27}
VENDORS = ["Northwind Supplies", "Acme Logistics", "Blue Harbour Print", "Kestrel IT Services", "Mira Catering"]


def _totals(r: np.random.Generator) -> np.ndarray:
    raw = r.uniform(500, 6000, N_DOCS)
    scaled = np.round(raw * TRUTH["total_sum"] / raw.sum(), 2)
    scaled[-1] = round(TRUTH["total_sum"] - scaled[:-1].sum(), 2)
    return scaled


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    totals = _totals(r)
    rows = []
    for i in range(N_DOCS):
        vendor = VENDORS[r.integers(len(VENDORS))]
        date = pd.Timestamp("2026-09-01") + pd.Timedelta(days=int(r.integers(0, 60)))
        number = f"INV-{int(r.integers(10000, 99999))}"
        if r.uniform() < 0.5:
            text = (f"Invoice {number}\nFrom: {vendor}\nDate: {date:%d/%m/%Y}\n"
                    f"Services as agreed.\nTOTAL DUE: {totals[i]:,.2f} EUR")
        else:
            text = (f"{vendor} — statement {number} issued {date:%B %d, %Y}.\n"
                    f"Amount payable {totals[i]:,.2f} EUR within 30 days.")
        rows.append((f"doc_{i + 1:03d}", text, vendor, date, float(totals[i])))
    return pd.DataFrame(rows, columns=["document_id", "document_text", "true_vendor", "true_date", "true_total"])


dataset = as_dataset(generate, TRUTH)

#: role -> column, for the pre-extraction coverage step (the extraction itself is the planned primitive).
ROLES = {"text": "document_text", "unit_id": "document_id"}
SQL_PARAMS: dict = {}


def _expect_coverage(out, ref) -> None:
    assert int(out["documents"].iloc[0]) == TRUTH["rows"] and int(out["with_total_line"].iloc[0]) == TRUTH["rows"]


SQL_EXPECT = {"totals": _expect_coverage}
