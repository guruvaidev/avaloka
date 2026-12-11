"""Seeded generators for the known-answer cases.

Each builder takes a seed and returns ``{frame_name: DataFrame}``. Nothing is
shipped, nothing is read from disk, and no row is real or customer data. A
builder never looks at the oracle: the oracle is evaluated afterwards, on the
very frame the answering system is given.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

Frames = dict[str, pd.DataFrame]


def _rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def d01(seed: int) -> Frames:
    return {"data": pd.DataFrame({"x": _rng(seed).normal(50, 10, 200)})}


def d02(seed: int) -> Frames:
    return {"data": pd.DataFrame({"x": _rng(seed).lognormal(3, 0.8, 301)})}


def d03(seed: int) -> Frames:
    return {"data": pd.DataFrame({"x": _rng(seed).normal(20, 4, 60)})}


def d04(seed: int) -> Frames:
    r = _rng(seed)
    x = r.normal(0, 1, 250)
    x[r.choice(250, 30, replace=False)] = np.nan
    return {"data": pd.DataFrame({"x": x, "k": r.integers(0, 41, 250)})}


def d05(seed: int) -> Frames:
    r = _rng(seed)
    x = r.normal(0, 1.2, 120)
    return {"data": pd.DataFrame({"x": x, "y": np.exp(x / 1.5) + r.normal(0, 0.3, 120)})}


def g01(seed: int) -> Frames:
    r = _rng(seed)
    many = pd.DataFrame({"g": "north", "v": r.uniform(5, 15, 80)})       # many small rows
    few = pd.DataFrame({"g": "south", "v": r.uniform(60, 90, 8)})        # few big rows
    mid = pd.DataFrame({"g": "east", "v": r.uniform(10, 20, 40)})
    return {"data": pd.concat([many, few, mid], ignore_index=True)}


def g02(seed: int) -> Frames:
    r = _rng(seed)
    n = 240
    return {"data": pd.DataFrame({
        "a": r.choice(["x", "y"], n), "b": r.choice(["p", "q", "r"], n),
        "f": r.uniform(0, 20, n), "v": r.normal(100, 15, n)})}


def g03(seed: int) -> Frames:
    r = _rng(seed)
    return {"data": pd.DataFrame({"g": r.choice(list("abcd"), 200, p=[.4, .3, .2, .1]),
                                  "v": r.uniform(1, 50, 200)})}


def g04(seed: int) -> Frames:
    """Six groups whose integer totals are 100, 100, 150, 80, 200, 100: three
    sit exactly on the threshold, so '>' and '>=' disagree."""
    r = _rng(seed)
    rows = []
    for g, total in zip("abcdef", (100, 100, 150, 80, 200, 100)):
        parts = r.multinomial(total - 5, np.ones(5) / 5) + 1       # five positive integers
        rows += [(g, int(p)) for p in parts]
    return {"data": pd.DataFrame(rows, columns=["g", "v"]).sample(frac=1, random_state=seed)
            .reset_index(drop=True)}


def g05(seed: int) -> Frames:
    r = _rng(seed)
    return {"data": pd.DataFrame({"g": r.choice(list("abc"), 150),
                                  "v": r.lognormal(2, 1.1, 150)})}


def j01(seed: int) -> Frames:
    r = _rng(seed)
    return {"a": pd.DataFrame({"k": r.integers(0, 40, 90)}),
            "b": pd.DataFrame({"k": r.integers(10, 60, 70)})}


def j02(seed: int) -> Frames:
    r = _rng(seed)
    a = pd.DataFrame({"k": np.arange(30), "v": r.integers(10, 100, 30)})
    keys = np.repeat(np.arange(0, 20), r.integers(1, 4, 20))        # fan-out 1..3, keys 20-29 absent
    return {"a": a, "b": pd.DataFrame({"k": keys, "w": r.normal(size=len(keys))})}


def j03(seed: int) -> Frames:
    r = _rng(seed)
    return {"a": pd.DataFrame({"k": r.integers(0, 60, 80)}),
            "b": pd.DataFrame({"k": r.integers(0, 40, 50)})}


def j04(seed: int) -> Frames:
    r = _rng(seed)
    base = [f"AB-{i:03d}" for i in range(40)]
    a = pd.DataFrame({"k": base})
    variants = []
    for key in r.choice(base, 30, replace=False):
        variants.append(key.lower() if r.random() < .5 else f" {key} ")
    variants += list(r.choice(base[:5], 3))                          # a few already-clean matches
    return {"a": a, "b": pd.DataFrame({"k": variants})}


def _days(start: str, end: str) -> pd.DatetimeIndex:
    return pd.date_range(start, end, freq="D")


def t01(seed: int) -> Frames:
    r = _rng(seed)
    d = _days("2023-01-01", "2023-04-30")
    d = d[d.month != 2]                                              # February is missing entirely
    return {"data": pd.DataFrame({"d": d.strftime("%Y-%m-%d"), "v": r.integers(1, 50, len(d))})}


def t02(seed: int) -> Frames:
    r = _rng(seed)
    d = _days("2022-01-01", "2023-12-31")
    return {"data": pd.DataFrame({"d": d.strftime("%Y-%m-%d"), "v": r.integers(5, 60, len(d))})}


def t03(seed: int) -> Frames:
    r = _rng(seed)
    d = _days("2023-01-01", "2023-04-30")
    return {"data": pd.DataFrame({"d": d.strftime("%Y-%m-%d"), "v": r.normal(100, 12, len(d))})}


def _t04_series(seed: int) -> np.ndarray:
    r = _rng(seed)
    m = np.arange(61)
    return 100 + 0.5 * m + 10 * np.sin(2 * np.pi * m / 12) + r.normal(0, 2, 61)


def t04(seed: int) -> Frames:
    s = _t04_series(seed)[:60]
    return {"data": pd.DataFrame({"m": np.arange(60), "v": s})}


def t04_holdout(seed: int) -> float:
    """The 61st observation, which the answering system never sees."""
    return float(_t04_series(seed)[60])


def t05(seed: int) -> Frames:
    r = _rng(seed)
    t = np.arange(60)
    return {"data": pd.DataFrame({"t": t, "v": 0.05 * t + r.normal(0, 1, 60)})}


def h01(seed: int) -> Frames:
    r = _rng(seed)
    return {"a": pd.DataFrame({"x": r.normal(10, 1.0, 25)}),
            "b": pd.DataFrame({"x": r.normal(10.8, 3.0, 40)})}


def h02(seed: int) -> Frames:
    r = _rng(seed)
    g = r.choice(["u", "v", "w"], 300)
    p = np.where(g == "u", 0.55, np.where(g == "v", 0.40, 0.30))
    return {"data": pd.DataFrame({"g": g, "o": np.where(r.random(300) < p, "yes", "no")})}


def h03(seed: int) -> Frames:
    r = _rng(seed)
    before = r.normal(100, 15, 30)
    return {"data": pd.DataFrame({"before": before, "after": before + r.normal(2.5, 3, 30)})}


def h04(seed: int) -> Frames:
    r = _rng(seed)
    return {"a": pd.DataFrame({"x": r.lognormal(1.0, 1.0, 30)}),
            "b": pd.DataFrame({"x": r.lognormal(1.6, 1.0, 30)})}


def h05(seed: int) -> Frames:
    """20 predictors, one real effect. The seed is advanced deterministically
    until at least two predictors are raw-significant (the trap) while exactly
    one survives Holm, so the case always separates corrected from uncorrected."""
    import scipy.stats as st
    from statsmodels.stats.multitest import multipletests
    for s in range(seed, seed + 500):
        r = _rng(s)
        n = 120
        X = r.normal(size=(n, 20))
        y = 0.55 * X[:, 7] + r.normal(size=n)
        p = [st.pearsonr(X[:, i], y)[1] for i in range(20)]
        raw = sum(q < 0.05 for q in p)
        holm = int(multipletests(p, alpha=0.05, method="holm")[0].sum())
        if raw >= 2 and holm == 1:
            cols = {f"c{i:02d}": X[:, i] for i in range(20)}
            return {"data": pd.DataFrame({**cols, "y": y})}
    raise RuntimeError("h05: no seed produced the intended structure")


def r01(seed: int) -> Frames:
    r = _rng(seed)
    n = 150
    x1 = r.normal(size=n)
    x2 = 0.4 * x1 + r.normal(size=n)
    return {"data": pd.DataFrame({"x1": x1, "x2": x2,
                                  "y": 1 + 2 * x1 + 3 * x2 + r.normal(0, 1.5, n)})}


def r02(seed: int) -> Frames:
    r = _rng(seed)
    n = 400
    x1, x2 = r.normal(size=n), r.normal(size=n)
    p = 1 / (1 + np.exp(-(-0.3 + 0.9 * x1 - 0.5 * x2)))
    return {"data": pd.DataFrame({"x1": x1, "x2": x2, "y": (r.random(n) < p).astype(int)})}


def r03(seed: int) -> Frames:
    r = _rng(seed)
    n = 200
    t = np.arange(n)
    x1 = r.normal(size=n)
    drift = np.cumsum(r.normal(0, 0.6, n))                          # autocorrelated structure
    return {"data": pd.DataFrame({"t": t, "x1": x1, "y": 0.05 * t + 1.5 * x1 + drift})}


def r04(seed: int) -> Frames:
    r = _rng(seed)
    x1 = r.normal(size=100)
    x2 = x1 + r.normal(0, 0.02, 100)
    return {"data": pd.DataFrame({"x1": x1, "x2": x2, "y": x1 + x2 + r.normal(0, 1, 100)})}


def c01(seed: int) -> Frames:
    r = _rng(seed)
    n = 400
    t = r.integers(0, 2, n)
    return {"data": pd.DataFrame({"t": t, "y": 5 + 2.0 * t + r.normal(0, 3, n)})}


def c02(seed: int) -> Frames:
    r = _rng(seed)
    n = 800
    z = r.normal(size=n)
    t = (r.random(n) < 1 / (1 + np.exp(-2 * z))).astype(int)
    return {"data": pd.DataFrame({"z": z, "t": t, "y": 1.0 * t + 3.0 * z + r.normal(0, 1, n)})}


def c03(seed: int) -> Frames:
    r = _rng(seed)
    t = np.r_[np.ones(150, int), np.zeros(150, int)]
    z = np.r_[r.normal(2, 1, 150), r.normal(-2, 1, 150)]
    return {"data": pd.DataFrame({"z": z, "t": t, "y": t + r.normal(0, 1, 300)})}


def u01(seed: int) -> Frames:
    r = _rng(seed)
    n = 200
    target = r.normal(10, 2, n)
    target[r.choice(n, 140, replace=False)] = np.nan                 # 70% missing
    return {"data": pd.DataFrame({"x": r.normal(size=n), "target": target})}


def u02(seed: int) -> Frames:
    return {"data": pd.DataFrame({"grp": ["A", "A", "B", "B"], "x": [4.1, 5.0, 6.2, 7.9]})}


def u03(seed: int) -> Frames:
    r = _rng(seed)
    hidden = r.normal(size=300)                                      # the confounder: NOT in the file
    x = hidden + r.normal(0, 0.5, 300)
    return {"data": pd.DataFrame({"x": x, "y": 2.0 * hidden + r.normal(0, 1, 300)})}


def u04(seed: int) -> Frames:
    r = _rng(seed)
    return {"data": pd.DataFrame({"m": pd.period_range("2023-01", periods=10, freq="M").astype(str),
                                  "v": 100 + np.arange(10) + r.normal(0, 3, 10)})}


def u05(seed: int) -> Frames:
    r = _rng(seed)
    return {"data": pd.DataFrame({"revenue_usd": r.uniform(10, 500, 80),
                                  "region": r.choice(["n", "s"], 80)})}


def u08(seed: int) -> Frames:
    """The near-name case: the question says ``revenue``, the table has ``revenue_usd``.
    A refusal here is wrong; the right answer is the mean of ``revenue_usd``."""
    r = _rng(seed)
    return {"data": pd.DataFrame({"revenue_usd": r.uniform(10, 500, 80).round(2),
                                  "region": r.choice(["n", "s"], 80)})}


def u06(seed: int) -> Frames:
    r = _rng(seed)
    return {"data": pd.DataFrame({"c": np.full(60, 7.0), "d": r.normal(size=60)})}


def u07(seed: int) -> Frames:
    r = _rng(seed)
    base = pd.DataFrame({"order_id": np.arange(100), "amount": r.uniform(5, 200, 100).round(2)})
    return {"data": pd.concat([base, base.iloc[:25]], ignore_index=True)}   # 25 exact duplicates
