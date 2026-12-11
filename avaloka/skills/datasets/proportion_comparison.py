"""Two acquisition channels with planted conversion rates 0.12 and 0.15.

Counts are planted exactly (180/1500 and 225/1500) so the difference is 3.0 pp,
then shuffled; every cell has well over 10 successes and failures so the z-test
is the headline. A few customers appear twice so the one-row-per-id guard bites.
"""

from __future__ import annotations

import numpy as np
import pandas as pd
from scipy import stats
from statsmodels.stats.proportion import proportion_confint, proportions_chisquare, proportions_ztest

from ._common import as_dataset, rng

SEED = 20261129
N_PER_GROUP = 1500
TRUTH = {"higher_group": "email", "rate_a": 0.12, "rate_b": 0.15, "difference": 0.03}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    frames = []
    for group, rate, base in (("paid_search", TRUTH["rate_a"], 10_000), ("email", TRUTH["rate_b"], 50_000)):
        converted = np.zeros(N_PER_GROUP, dtype=int)
        converted[: int(round(rate * N_PER_GROUP))] = 1
        r.shuffle(converted)
        ids = base + np.arange(N_PER_GROUP)
        frames.append(pd.DataFrame({"customer_id": ids, "channel": group, "converted": converted}))
    df = pd.concat(frames, ignore_index=True)
    # duplicate rows for 20 customers, same outcome: the id collapse must not change the rates
    dup = df.sample(20, random_state=seed)
    df = pd.concat([df, dup], ignore_index=True)
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame) -> dict:
    per_unit = df.groupby(["channel", "customer_id"], as_index=False)["converted"].max()
    assert set(per_unit["converted"].unique()) <= {0, 1}
    g = per_unit.groupby("channel")["converted"].agg(["sum", "count"])
    assert len(g) == 2
    (ga, (sa, na)), (gb, (sb, nb)) = sorted(g.iterrows(), key=lambda kv: kv[1]["sum"] / kv[1]["count"])
    counts, nobs = np.array([sb, sa]), np.array([nb, na])
    normal_ok = all(min(s, n - s) >= 10 for s, n in zip(counts, nobs))
    if normal_ok:
        stat, p = proportions_ztest(counts, nobs)
        test = "two_proportion_z"
    else:
        p = stats.fisher_exact([[sb, nb - sb], [sa, na - sa]]).pvalue
        test = "fisher_exact"
    chi_p = float(proportions_chisquare(counts, nobs)[1])
    lo_a, hi_a = proportion_confint(sa, na, method="wilson")
    lo_b, hi_b = proportion_confint(sb, nb, method="wilson")
    pa, pb = sa / na, sb / nb
    diff = pb - pa
    se = np.sqrt(pa * (1 - pa) / na + pb * (1 - pb) / nb)
    return {"higher_group": gb, "lower_group": ga, "rate_a": float(pa), "rate_b": float(pb),
            "difference": float(diff), "difference_interval": [float(diff - 1.96 * se), float(diff + 1.96 * se)],
            "relative_change": float(diff / pa), "wilson_a": [float(lo_a), float(hi_a)],
            "wilson_b": [float(lo_b), float(hi_b)], "headline_test": test, "p": float(p), "chi_square_p": chi_p,
            "wording": "differs between"}


def check(result: dict) -> None:
    assert result["higher_group"] == TRUTH["higher_group"], result
    assert abs(result["rate_a"] - TRUTH["rate_a"]) < 1e-9 and abs(result["rate_b"] - TRUTH["rate_b"]) < 1e-9, result
    lo, hi = result["difference_interval"]
    assert lo <= TRUTH["difference"] <= hi, result
    assert result["wilson_a"][0] <= TRUTH["rate_a"] <= result["wilson_a"][1], result
    assert result["wilson_b"][0] <= TRUTH["rate_b"] <= result["wilson_b"][1], result
    assert result["headline_test"] == "two_proportion_z" and result["p"] < 0.05, result
    assert result["wording"] == "differs between", result


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"outcome": "converted", "dimension": "channel", "unit_id": "customer_id"}
SQL_PARAMS: dict = {}


def _expect_counts(out, ref) -> None:
    rates = out.set_index("grp")["rate"]
    assert abs(rates[ref["lower_group"]] - ref["rate_a"]) < 1e-9 and abs(rates[ref["higher_group"]] - ref["rate_b"]) < 1e-9
    assert (out["trials"] == 1500).all()


SQL_EXPECT = {"counts": _expect_counts}
