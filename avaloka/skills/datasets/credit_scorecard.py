"""Applicants with a 6% default rate, three informative features, two noise and one leak.

Default log-odds rise with debt-to-income and utilisation and fall with credit
history; ``age_of_phone`` and ``postcode_digit`` carry nothing. ``collections_status``
is written after the outcome and agrees with it 99% of the time, so the leakage
guard must remove it before it inflates every metric.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats
from sklearn.metrics import roc_auc_score

from avaloka.stats import detect_target_leakage

from ._common import as_dataset, rng

SEED = 20261129
N = 4000
TRUTH = {"strong_features": ["debt_to_income", "utilisation", "credit_history_months"],
         "leak_column": "collections_status", "min_gini_oot": 0.4, "min_ks_oot": 0.3}
CANDIDATES = ["debt_to_income", "utilisation", "credit_history_months", "age_of_phone", "postcode_digit"]
MAX_BINS, MIN_BIN_SHARE, MIN_BADS = 8, 0.05, 30
IV_MIN, IV_SUSPECT, LEAK_AUC = 0.1, 0.5, 0.95
SCORE_DECIMALS = 9


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    dti = np.clip(r.normal(0.32, 0.12, N), 0.02, 0.9)
    util = np.clip(r.beta(2, 3, N), 0, 1)
    hist = np.clip(r.gamma(3, 30, N), 3, 400)
    logit = -3.6 + 9.0 * (dti - 0.32) + 4.0 * (util - 0.4) - 0.012 * (hist - 90)
    default = r.random(N) < 1 / (1 + np.exp(-logit))
    flip = r.random(N) < 0.01
    collections = np.where(default ^ flip, "in_collections", "none")
    dates = pd.Timestamp("2024-01-01") + pd.to_timedelta(r.integers(0, 730, N), unit="D")
    return pd.DataFrame({
        "application_id": np.arange(1, N + 1), "application_date": dates,
        "debt_to_income": np.round(dti, 3), "utilisation": np.round(util, 3),
        "credit_history_months": np.round(hist, 0), "age_of_phone": r.integers(1, 60, N),
        "postcode_digit": r.integers(0, 10, N), "collections_status": collections,
        "defaulted": default.astype(int),
    }).sort_values("application_date").reset_index(drop=True)


def _monotone_bins(x: pd.Series, y: pd.Series) -> pd.DataFrame | None:
    """Quantile bins merged until the bad rate is monotone and every bin is big enough."""
    for q in range(MAX_BINS, 1, -1):
        try:
            cut = pd.qcut(x, q, duplicates="drop")
        except ValueError:
            continue
        t = pd.DataFrame({"bin": cut, "y": y}).groupby("bin", observed=True)["y"].agg(["size", "sum"])
        t["rate"] = t["sum"] / t["size"]
        d = np.diff(t["rate"].to_numpy())
        if len(t) >= 2 and (t["size"] >= MIN_BIN_SHARE * len(x)).all() and (t["sum"] >= MIN_BADS).all() \
                and ((d >= 0).all() or (d <= 0).all()):
            return t
    return None


def _woe_iv(t: pd.DataFrame) -> tuple[pd.Series, float]:
    goods = (t["size"] - t["sum"]) / (t["size"] - t["sum"]).sum()
    bads = t["sum"] / t["sum"].sum()
    woe = np.log(goods / bads)
    return woe, float(((goods - bads) * woe).sum())


def reference(df: pd.DataFrame) -> dict:
    d = df.sort_values("application_date")
    cut = d["application_date"].quantile(0.75)
    train, valid = d[d["application_date"] < cut], d[d["application_date"] >= cut]
    columns = [{"name": c, "role": "dimension" if d[c].dtype == object else "measure",
                "unique_pct": d[c].nunique() / len(d)} for c in d.columns if c not in ("application_id", "defaulted")]
    leaks = {f["column"] for f in detect_target_leakage(train, "defaulted", columns)}
    for c in [col["name"] for col in columns if col["name"] != "application_date"]:
        x = train[c] if train[c].dtype != object else train[c].map(train.groupby(c)["defaulted"].mean())
        if max(roc_auc_score(train["defaulted"], x), roc_auc_score(train["defaulted"], -x)) > LEAK_AUC:
            leaks.add(c)
    usable = [c for c in CANDIDATES if c not in leaks]
    iv, bins = {}, {}
    for c in usable:
        t = _monotone_bins(train[c], train["defaulted"])
        if t is None:
            continue
        woe, value = _woe_iv(t)
        iv[c], bins[c] = value, (t, woe)
    selected = [c for c, v in sorted(iv.items(), key=lambda kv: -kv[1]) if IV_MIN < v]
    suspect = [c for c in selected if iv[c] > IV_SUSPECT]
    assert train["defaulted"].sum() >= 20 * len(selected)

    def woe_frame(part: pd.DataFrame) -> pd.DataFrame:
        out = {}
        for c in selected:
            t, woe = bins[c]
            edges = [iv_.left for iv_ in t.index] + [t.index[-1].right]
            edges[0], edges[-1] = -np.inf, np.inf
            out[c] = pd.cut(part[c], edges, labels=False).map(dict(enumerate(woe.to_numpy()))).astype(float)
        return pd.DataFrame(out, index=part.index)

    fit = sm.Logit(train["defaulted"], sm.add_constant(woe_frame(train))).fit(disp=0)
    # The score takes one value per combination of bins, and applicants in the same
    # combination must tie. The matrix product that makes it does not add in the same
    # order on every CPU and BLAS build, so equal scores can differ in the last bit and
    # the rank statistics below would split ties differently from one machine to the next.
    # Rounding far below the gap between distinct scores (about 4e-3) and far above that
    # noise (about 1e-15) makes the ties exact everywhere.
    score = fit.predict(sm.add_constant(woe_frame(valid))).round(SCORE_DECIMALS)
    auc = roc_auc_score(valid["defaulted"], score)
    ks = stats.ks_2samp(score[valid["defaulted"] == 1], score[valid["defaulted"] == 0]).statistic
    return {"excluded_as_leak": sorted(leaks), "iv": iv, "selected": selected, "suspect": suspect,
            "gini_oot": float(2 * auc - 1), "ks_oot": float(ks),
            "validation_goods": int((valid["defaulted"] == 0).sum()), "validation_bads": int(valid["defaulted"].sum()),
            "cut_date": str(cut.date())}


def check(result: dict) -> None:
    assert TRUTH["leak_column"] in result["excluded_as_leak"], result["excluded_as_leak"]
    assert sorted(result["selected"]) == sorted(TRUTH["strong_features"]), result["selected"]
    # a suspiciously strong feature is re-checked, not dropped: none of them is a leak
    assert not set(result["suspect"]) & set(result["excluded_as_leak"]), result
    assert result["gini_oot"] >= TRUTH["min_gini_oot"] and result["ks_oot"] >= TRUTH["min_ks_oot"], result
    assert result["validation_bads"] >= 50, result["validation_bads"]


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"outcome": "defaulted", "measure": "debt_to_income", "timestamp": "application_date",
         "unit_id": "application_id", "dimension": "collections_status"}
SQL_PARAMS: dict = {}


def _expect_oot_split(out, ref) -> None:
    v = out[out["split"] == "validate"]
    assert int(v["bad"].sum()) == ref["validation_bads"] and int((v["bad"] == 0).sum()) == ref["validation_goods"]


def _expect_woe_iv(out, ref) -> None:
    # debt_to_income is the strongest feature; its decile-WoE IV on the training slice is well above 0.1
    assert float(out["iv"].iloc[0]) > 0.1
    assert (out["bads"] >= 30).all()


SQL_EXPECT = {"oot_split": _expect_oot_split, "woe_iv": _expect_woe_iv}
