"""Forty SKUs over 52 weeks, ten of each Syntetos-Boylan class.

ADI (mean interval between non-zero weeks) splits at 1.32 and CV² of the
non-zero sizes at 0.49: smooth (low, low), intermittent (high, low), erratic
(low, high), lumpy (high, high). The Croston forecast is a demand rate per week.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
N_WEEKS, PER_CLASS = 52, 10
ADI_CUT, CV2_CUT = 1.32, 0.49
CLASSES = ("smooth", "intermittent", "erratic", "lumpy")
TRUTH = {"class_counts": {"smooth": 10, "intermittent": 10, "erratic": 10, "lumpy": 10}, "min_correct": 36}


def _series(r: np.random.Generator, cls: str) -> np.ndarray:
    p_nonzero = 0.95 if cls in ("smooth", "erratic") else 0.3
    hit = r.random(N_WEEKS) < p_nonzero
    if cls in ("smooth", "intermittent"):
        size = r.normal(20, 2.0, N_WEEKS).clip(1)               # CV² ≈ 0.01
    else:
        size = r.lognormal(np.log(20), 1.5, N_WEEKS).clip(1)     # CV² well above 0.49
    return np.where(hit, np.round(size), 0.0)


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for i, cls in enumerate(c for c in CLASSES for _ in range(PER_CLASS)):
        y = _series(r, cls)
        for w in range(N_WEEKS):
            rows.append((f"SKU{i:03d}", cls, pd.Timestamp("2025-01-06") + pd.Timedelta(weeks=w), y[w]))
    return pd.DataFrame(rows, columns=["sku", "planted_class", "week", "units"])


def classify(adi: float, cv2: float) -> str:
    if adi < ADI_CUT:
        return "smooth" if cv2 < CV2_CUT else "erratic"
    return "intermittent" if cv2 < CV2_CUT else "lumpy"


def croston(y: np.ndarray, alpha: float = 0.1) -> float:
    """Croston's demand rate per period: smoothed size over smoothed interval."""
    nz = np.flatnonzero(y)
    if len(nz) < 2:
        return float(y.mean())
    size, interval = y[nz[0]], float(nz[0] + 1)
    gap = 0
    for t in range(nz[0] + 1, len(y)):
        gap += 1
        if y[t] > 0:
            size += alpha * (y[t] - size)
            interval += alpha * (gap - interval)
            gap = 0
    return float(size / interval)


def reference(df: pd.DataFrame) -> dict:
    out = []
    for sku, g in df.sort_values("week").groupby("sku"):
        y = g["units"].to_numpy()
        nz = np.flatnonzero(y)
        adi = float(np.mean(np.diff(nz))) if len(nz) > 1 else float(len(y))
        sizes = y[nz]
        cv2 = float((sizes.std(ddof=1) / sizes.mean()) ** 2) if len(sizes) > 1 else 0.0
        out.append({"sku": sku, "adi": adi, "cv2": cv2, "class": classify(adi, cv2), "rate": croston(y),
                    "planted": g["planted_class"].iloc[0]})
    tbl = pd.DataFrame(out)
    counts = tbl["class"].value_counts().reindex(CLASSES, fill_value=0)
    return {"class_counts": {k: int(v) for k, v in counts.items()}, "correct": int((tbl["class"] == tbl["planted"]).sum()),
            "n_skus": len(tbl), "rates_positive": bool((tbl["rate"] > 0).all())}


def check(result: dict) -> None:
    assert result["correct"] >= TRUTH["min_correct"], result
    for cls, n in TRUTH["class_counts"].items():
        assert abs(result["class_counts"][cls] - n) <= 2, result
    assert result["rates_positive"], result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "units", "timestamp": "week", "unit_id": "sku", "dimension": "planted_class"}
SQL_PARAMS: dict = {}


def _expect_adi_cv2(out, ref) -> None:
    counts = out["class"].value_counts().to_dict()
    assert all(abs(counts.get(k, 0) - v) <= 2 for k, v in ref["class_counts"].items())
    assert len(out) == ref["n_skus"]


SQL_EXPECT = {"adi_cv2": _expect_adi_cv2}
