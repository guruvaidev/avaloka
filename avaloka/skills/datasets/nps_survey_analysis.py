"""Twelve hundred survey responses with a planted NPS of 32 and one weak segment.

Promoter/passive/detractor counts are fixed per segment, so the overall NPS is
32 and the ``enterprise`` segment's is 10. The reason column holds the strings
``None`` and ``N/A`` as real answers (``None`` is the most common) beside true
non-response, which is a missing value.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
#: segment → (n, promoters, detractors); passives are the rest
SEGMENTS = {"smb": (900, 495, 141), "enterprise": (300, 105, 75)}
REASONS = ["None", "price", "support", "features", "N/A", "onboarding"]
REASON_P = [0.35, 0.18, 0.15, 0.12, 0.10, 0.10]
NON_RESPONSE = 0.08
TRUTH = {"nps": 32, "low_segment": "enterprise", "low_segment_nps": 10, "top_reason": "None"}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    rows = []
    for seg, (n, prom, det) in SEGMENTS.items():
        scores = np.concatenate([r.integers(9, 11, prom), r.integers(0, 7, det), r.integers(7, 9, n - prom - det)])
        reasons = r.choice(REASONS, n, p=REASON_P).astype(object)
        reasons[r.random(n) < NON_RESPONSE] = None
        rows += list(zip([seg] * n, scores, reasons))
    df = pd.DataFrame(rows, columns=["segment", "score", "reason"])
    df.insert(0, "response_id", np.arange(1, len(df) + 1))
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def _nps(scores: np.ndarray, axis=None) -> float:
    scores = np.asarray(scores)
    return 100 * (np.mean(scores >= 9, axis=axis) - np.mean(scores <= 6, axis=axis))


def reference(df: pd.DataFrame, min_segment_n: int = 100) -> dict:
    from scipy.stats import bootstrap

    scores = df["score"].to_numpy()
    boot = bootstrap((scores,), _nps, n_resamples=2000, random_state=0, method="percentile", vectorized=True)
    seg = {s: {"n": int(len(g)), "nps": round(float(_nps(g["score"].to_numpy())), 1)}
           for s, g in df.groupby("segment") if len(g) >= min_segment_n}
    low = min(seg, key=lambda s: seg[s]["nps"])
    answered = df["reason"].notna()
    reasons = df.loc[answered, "reason"].astype(str).value_counts()        # 'None'/'N/A' are categories
    return {"n": int(len(df)), "nps": round(float(_nps(scores)), 1),
            "nps_ci": [round(float(boot.confidence_interval.low), 1), round(float(boot.confidence_interval.high), 1)],
            "segments": seg, "low_segment": low, "low_segment_nps": seg[low]["nps"],
            "top_reason": str(reasons.index[0]), "reason_counts": reasons.to_dict(),
            "non_response_rate": round(float(1 - answered.mean()), 3)}


def check(result: dict) -> None:
    assert abs(result["nps"] - TRUTH["nps"]) <= 1, result["nps"]
    lo, hi = result["nps_ci"]
    assert lo <= TRUTH["nps"] <= hi, result["nps_ci"]
    assert result["low_segment"] == TRUTH["low_segment"], result["segments"]
    assert abs(result["low_segment_nps"] - TRUTH["low_segment_nps"]) <= 3, result["segments"]
    assert result["top_reason"] == TRUTH["top_reason"], result["reason_counts"]
    assert 0.04 <= result["non_response_rate"] <= 0.12, result["non_response_rate"]


dataset = as_dataset(generate, TRUTH)

#: role -> column, parameters and expectations for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "score", "dimension": "segment", "text": "reason", "unit_id": "response_id"}
SQL_PARAMS: dict = {}


def _expect_nps(out, ref) -> None:
    row = out.iloc[0]
    assert int(row["respondents"]) == ref["n"] and abs(row["nps"] - ref["nps"]) < 0.05 and row["out_of_scale"] == 0


def _expect_reasons(out, ref) -> None:
    assert out["reason"].iloc[0] == ref["top_reason"]
    assert int(out["responses"].iloc[0]) == ref["reason_counts"][ref["top_reason"]]


SQL_EXPECT = {"nps": _expect_nps, "reasons": _expect_reasons}
