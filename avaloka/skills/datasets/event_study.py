"""Sixty tickers, 80 trading days, one announcement date. The treated half earns
an extra two percent on the announcement day; a market model fitted on the
estimation window turns that into the abnormal return the skill must find."""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from scipy import stats

from ._common import as_dataset, rng

SEED = 20261129
N_TICKERS, N_DAYS, EVENT_DAY = 60, 80, 70            # day index of the event
EST_WINDOW, EVENT_WINDOW = (-70, -6), (-1, 1)
TRUTH = {"treated_car": 0.02, "control_car": 0.0}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    dates = pd.bdate_range("2026-01-02", periods=N_DAYS)
    market = r.normal(0.0005, 0.01, N_DAYS)
    rows = []
    for i in range(N_TICKERS):
        alpha, beta = r.normal(0, 0.0003), r.uniform(0.6, 1.4)
        treated = i < N_TICKERS // 2
        ret = alpha + beta * market + r.normal(0, 0.01, N_DAYS)
        if treated:
            ret[EVENT_DAY] += TRUTH["treated_car"]
        for d in range(N_DAYS):
            rows.append((f"T{i + 1:02d}", dates[d], round(float(ret[d]), 6), round(float(market[d]), 6),
                         dates[EVENT_DAY], treated))
    return pd.DataFrame(rows, columns=["ticker", "date", "return", "market_return", "event_date", "treated"])


def _interval(x: np.ndarray) -> list[float]:
    m, se = x.mean(), x.std(ddof=1) / np.sqrt(len(x))
    t = stats.t.ppf(0.975, len(x) - 1)
    return [float(m - t * se), float(m + t * se)]


def reference(df: pd.DataFrame) -> dict:
    d = df.copy()
    trading = {dt: i for i, dt in enumerate(sorted(d["date"].unique()))}
    d["rel_day"] = d["date"].map(trading) - d["event_date"].map(trading)
    cars = {}
    for ticker, g in d.groupby("ticker"):
        est = g[(g["rel_day"] >= EST_WINDOW[0]) & (g["rel_day"] <= EST_WINDOW[1])]
        ev = g[(g["rel_day"] >= EVENT_WINDOW[0]) & (g["rel_day"] <= EVENT_WINDOW[1])]
        fit = sm.OLS(est["return"], sm.add_constant(est["market_return"])).fit()
        ar = ev["return"] - fit.predict(sm.add_constant(ev["market_return"], has_constant="add"))
        cars[ticker] = (float(ar.sum()), bool(g["treated"].iloc[0]))
    treated = np.array([c for c, t in cars.values() if t])
    control = np.array([c for c, t in cars.values() if not t])
    assert len(treated) >= 30 and len(control) >= 30
    return {"treated_car": float(treated.mean()), "treated_ci": _interval(treated),
            "control_car": float(control.mean()), "control_ci": _interval(control),
            "treated_p": float(stats.ttest_1samp(treated, 0).pvalue),
            "n_treated": int(len(treated)), "n_control": int(len(control)),
            "event_dates": int(d["event_date"].nunique())}


def check(result: dict) -> None:
    lo, hi = result["treated_ci"]
    assert lo <= TRUTH["treated_car"] <= hi and lo > 0, result
    lo, hi = result["control_ci"]
    assert lo <= TRUTH["control_car"] <= hi, result
    assert result["treated_p"] < 0.01, result


dataset = as_dataset(generate, TRUTH)

ROLES = {"unit_id": "ticker", "timestamp": "date", "measure": "return", "key": "market_return", "arm": "treated"}
SQL_PARAMS: dict = {}


def _expect_relative_days(out, ref) -> None:
    assert len(out) == len(generate()) and (out[out["rel_day"] == 0].groupby("ticker").size() == 1).all()


SQL_EXPECT = {"relative_days": _expect_relative_days}
