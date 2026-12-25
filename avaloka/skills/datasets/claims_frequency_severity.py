"""Policies with exposure; frequency and severity planted on named segments.

Claim frequency per policy-year is ``TRUTH["frequency_rr_north"]`` times higher in the
North and ``TRUTH["frequency_rr_flat"]`` times higher for flats; water-damage claims
are ``TRUTH["severity_ratio_water"]`` times as costly. The current year's water-damage
claims rise only in the North and West, so the segment comparison has two regions to name.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.genmod.families import Gamma, NegativeBinomial, Poisson

from ._common import as_dataset, rng

SEED = 20261129
N_POLICIES = 3000
REGIONS = ["North", "South", "East", "West"]
PERILS = ["water", "fire", "theft", "storm"]
TRUTH = {"frequency_rr_north": 1.5, "frequency_rr_flat": 1.5, "severity_ratio_water": 1.2,
         "regions_with_rise": ["North", "West"]}
MIN_CLAIMS_PER_LEVEL, OVERDISPERSION, CAP_Q = 30, 1.5, 0.995


def generate(seed: int = SEED) -> pd.DataFrame:
    """One row per policy-year: policy attributes, exposure, claim count and total amount,
    with the peril of the (first) claim so the water-damage rise can be seen."""
    r = rng(seed)
    rows = []
    for year in (2025, 2026):
        region = r.choice(REGIONS, N_POLICIES)
        ptype = r.choice(["house", "flat"], N_POLICIES, p=[0.6, 0.4])
        exposure = np.round(r.uniform(0.25, 1.0, N_POLICIES), 2)
        base = 0.30
        rate = base * np.where(region == "North", TRUTH["frequency_rr_north"], 1.0) \
            * np.where(ptype == "flat", TRUTH["frequency_rr_flat"], 1.0)
        counts = r.poisson(rate * exposure)
        peril_p = np.array([0.35, 0.2, 0.25, 0.2])
        for i in range(N_POLICIES):
            # water claims rise in 2026 only in North and West
            p = peril_p.copy()
            if year == 2026 and region[i] in TRUTH["regions_with_rise"]:
                p = np.array([0.70, 0.10, 0.10, 0.10])
            peril = r.choice(PERILS, p=p) if counts[i] > 0 else None
            amount = 0.0
            if counts[i] > 0:
                scale = 2500 * (TRUTH["severity_ratio_water"] if peril == "water" else 1.0)
                amount = float(r.gamma(2.0, scale / 2.0, counts[i]).sum())
            rows.append((year, region[i], ptype[i], exposure[i], int(counts[i]), peril, round(amount, 2)))
    return pd.DataFrame(rows, columns=["policy_year", "region", "property_type", "exposure", "claim_count",
                                       "peril", "claim_amount"])


def reference(df: pd.DataFrame) -> dict:
    d = df[df["exposure"] > 0].copy()
    excluded = len(df) - len(d)
    # Segment comparison: water-damage claims per exposure, this year vs last, by region.
    water = d.assign(w=(d["peril"] == "water") * d["claim_count"]).groupby(["region", "policy_year"]) \
        .agg(w=("w", "sum"), e=("exposure", "sum"))
    rate = (water["w"] / water["e"]).unstack("policy_year")
    rise = rate[2026] / rate[2025]
    regions_with_rise = sorted(str(x) for x in rise[rise > 1.25].index)
    # Frequency: Poisson with log-exposure offset; levels under 30 claims merged.
    for col in ("region", "property_type"):
        thin = d.groupby(col)["claim_count"].sum()
        d[col] = d[col].where(d[col].map(thin) >= MIN_CLAIMS_PER_LEVEL, "other")
    X = pd.get_dummies(d[["region", "property_type"]], drop_first=False, dtype=float) \
        .drop(columns=["region_South", "property_type_house"])
    X = sm.add_constant(X)
    pois = sm.GLM(d["claim_count"], X, family=Poisson(), offset=np.log(d["exposure"])).fit()
    dispersion = float(pois.pearson_chi2 / pois.df_resid)
    freq = pois if dispersion <= OVERDISPERSION else \
        sm.GLM(d["claim_count"], X, family=NegativeBinomial(), offset=np.log(d["exposure"])).fit()
    ci = np.exp(freq.conf_int())
    rr = {k: {"rr": float(np.exp(freq.params[k])), "interval": [float(ci.loc[k, 0]), float(ci.loc[k, 1])]}
          for k in X.columns if k != "const"}
    # Severity: Gamma on positive single-claim rows, capped at the 99.5th percentile.
    sev = d[(d["claim_amount"] > 0) & (d["claim_count"] == 1)].copy()
    cap = sev["claim_amount"].quantile(CAP_Q)
    sev["capped"] = sev["claim_amount"].clip(upper=cap)
    Xs = sm.add_constant(pd.DataFrame({"water": (sev["peril"] == "water").astype(float)}, index=sev.index))
    gam = sm.GLM(sev["capped"], Xs, family=Gamma(link=sm.families.links.Log())).fit()
    sci = np.exp(gam.conf_int().loc["water"])
    return {"regions_with_rise": regions_with_rise, "frequency_rr": rr, "dispersion": dispersion,
            "family": "poisson" if freq is pois else "negative_binomial",
            "severity_ratio_water": float(np.exp(gam.params["water"])), "severity_interval": [float(sci[0]), float(sci[1])],
            "capped_claims": int((sev["claim_amount"] > cap).sum()), "cap": float(cap), "excluded_no_exposure": excluded}


def check(result: dict) -> None:
    assert result["regions_with_rise"] == TRUTH["regions_with_rise"], result["regions_with_rise"]
    for key, truth in (("region_North", TRUTH["frequency_rr_north"]), ("property_type_flat", TRUTH["frequency_rr_flat"])):
        lo, hi = result["frequency_rr"][key]["interval"]
        assert lo <= truth <= hi and lo > 1.0, (key, result["frequency_rr"][key])
    lo, hi = result["severity_interval"]
    assert lo <= TRUTH["severity_ratio_water"] <= hi and lo > 1.0, result["severity_interval"]
    assert result["dispersion"] < OVERDISPERSION and result["family"] == "poisson", result["dispersion"]


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"measure": "claim_count", "dimension": "region", "timestamp": "policy_year"}
SQL_PARAMS: dict = {}


def _expect_segment_counts(out, ref) -> None:
    water = out[out["peril"] == "water"]
    rising = water[water["claims_now"] / water["claims_prior"] > 1.25]
    assert sorted(rising["region"]) == ref["regions_with_rise"]


def _expect_pure_premium(out, ref) -> None:
    assert (out["pure_premium"] > 0).all() and len(out) == out[["region", "property_type"]].drop_duplicates().shape[0]


SQL_EXPECT = {"segment_counts": _expect_segment_counts, "pure_premium": _expect_pure_premium}
