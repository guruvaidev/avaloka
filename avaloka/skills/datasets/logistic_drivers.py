"""Won/lost deals with a planted log-odds: referral helps, a discount does not,
and deal size adds a little per thousand. Odds ratios are the truth."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from sklearn.metrics import roc_auc_score

from ._common import as_dataset, rng

SEED = 20261129
N = 1500
TRUTH = {"odds_ratio_referral": 2.2255, "odds_ratio_discount": 0.6065, "odds_ratio_deal_size_k": 1.0202,
         "separation": False, "events_per_predictor_ok": True}
PREDICTORS = ["source_referral", "discount_given", "deal_size_k"]


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    ref = r.binomial(1, 0.3, N)
    disc = r.binomial(1, 0.4, N)
    size = np.round(r.uniform(5, 100, N), 1)
    logit = -1 + 0.8 * ref - 0.5 * disc + 0.02 * size
    won = r.binomial(1, 1 / (1 + np.exp(-logit)))
    return pd.DataFrame({"opportunity_id": np.arange(1, N + 1), "source_referral": ref,
                         "discount_given": disc, "deal_size_k": size, "won": won})


def reference(df: pd.DataFrame) -> dict:
    X = sm.add_constant(df[PREDICTORS].astype(float))
    y = df["won"].astype(int)
    events = int(min(y.sum(), len(y) - y.sum()))
    epp_ok = events >= 10 * len(PREDICTORS)
    # quasi-complete separation: a binary predictor with no events (or no non-events) in a level
    separation = any(df.groupby(c)["won"].mean().isin([0.0, 1.0]).any()
                     for c in PREDICTORS if df[c].nunique() == 2)
    fit = sm.Logit(y, X).fit(disp=0)
    ci = np.exp(fit.conf_int())
    proba = fit.predict(X)
    deciles = pd.qcut(proba, 10, labels=False, duplicates="drop")
    calib = pd.DataFrame({"pred": proba, "obs": y}).groupby(deciles).mean()
    return {"odds_ratio": {c: float(np.exp(fit.params[c])) for c in PREDICTORS},
            "odds_ratio_ci": {c: [float(ci.loc[c, 0]), float(ci.loc[c, 1])] for c in PREDICTORS},
            "auc": float(roc_auc_score(y, proba)), "events": events, "events_per_predictor_ok": bool(epp_ok),
            "separation": bool(separation), "calibration_max_gap": float((calib["pred"] - calib["obs"]).abs().max())}


def check(result: dict) -> None:
    for c, key in (("source_referral", "odds_ratio_referral"), ("discount_given", "odds_ratio_discount"),
                   ("deal_size_k", "odds_ratio_deal_size_k")):
        lo, hi = result["odds_ratio_ci"][c]
        assert lo <= TRUTH[key] <= hi, (c, result["odds_ratio_ci"][c])
    assert result["separation"] is TRUTH["separation"] and result["events_per_predictor_ok"] is True, result
    assert 0.6 <= result["auc"] <= 0.85, result["auc"]


dataset = as_dataset(generate, TRUTH)

ROLES = {"outcome": "won", "measure": "deal_size_k", "dimension": "source_referral", "unit_id": "opportunity_id"}
SQL_PARAMS: dict = {}


def _expect_rates(out, ref) -> None:
    by = out.set_index("source_referral")["event_rate"]
    assert by[1] > by[0]                                   # referrals win more: the planted +0.8 log-odds


SQL_EXPECT = {"rates_by_group": _expect_rates}
