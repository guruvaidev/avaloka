"""Two sales regions, three deal sizes, a planted reversal.

Region B wins more often within every deal size, but B's mix is heavy in large
deals, which close rarely for everyone, so B's crude win rate is lower. Counts
per cell are planted exactly so the reversal is in the data, not in the noise.
"""

from __future__ import annotations

import numpy as np
import pandas as pd

from ._common import as_dataset, rng

SEED = 20261129
#: (region, deal_size) -> (n, wins). Within-stratum rate: B > A everywhere.
CELLS = {
    ("A", "small"): (600, 420),   # 0.70
    ("A", "medium"): (250, 100),  # 0.40
    ("A", "large"): (100, 10),    # 0.10
    ("B", "small"): (100, 80),    # 0.80
    ("B", "medium"): (250, 125),  # 0.50
    ("B", "large"): (600, 120),   # 0.20
}
TRUTH = {"overall_higher": "A", "within_strata_higher": "B", "confounder": "deal_size", "reversal": True}


def generate(seed: int = SEED) -> pd.DataFrame:
    r = rng(seed)
    frames = []
    for (region, size), (n, wins) in CELLS.items():
        won = np.zeros(n, dtype=int)
        won[:wins] = 1
        r.shuffle(won)
        frames.append(pd.DataFrame({"region": region, "deal_size": size, "won": won}))
    df = pd.concat(frames, ignore_index=True)
    df.insert(0, "opportunity_id", r.permutation(np.arange(10_000, 10_000 + len(df))))
    return df.sample(frac=1.0, random_state=seed).reset_index(drop=True)


def reference(df: pd.DataFrame, group: str = "region", target: str = "won") -> dict:
    crude = df.groupby(group)[target].mean()
    ga, gb = sorted(crude.index)
    overall_higher = ga if crude[ga] > crude[gb] else gb
    candidates = [c for c in df.columns if c not in (group, target) and df[c].dtype == object
                  and 2 <= df[c].nunique() <= 12]
    out = {"overall_higher": overall_higher, "crude": {k: float(v) for k, v in crude.items()}, "confounders": {}}
    for c in candidates:
        cell = df.groupby([c, group])[target].agg(["mean", "count"]).unstack(group)
        kept = cell[(cell["count"][ga] >= 30) & (cell["count"][gb] >= 30)]
        if kept.empty:
            continue
        directions = {s: (ga if kept["mean"].loc[s, ga] > kept["mean"].loc[s, gb] else gb) for s in kept.index}
        share = df[c].value_counts(normalize=True)
        std = {g: float(sum(kept["mean"].loc[s, g] * share[s] for s in kept.index) / share[kept.index].sum())
               for g in (ga, gb)}
        same = len(set(directions.values())) == 1
        within = next(iter(directions.values())) if same else None
        verdict = "reversal" if same and within != overall_higher else ("same_direction" if same else "mixed")
        out["confounders"][c] = {"verdict": verdict, "within_strata_higher": within, "standardised": std,
                                 "strata_kept": list(kept.index), "mix_shares": {
                                     g: {s: float(v) for s, v in df.loc[df[group] == g, c].value_counts(normalize=True).items()}
                                     for g in (ga, gb)}}
    rev = [c for c, v in out["confounders"].items() if v["verdict"] == "reversal"]
    out["reversal"] = bool(rev)
    out["confounder"] = rev[0] if rev else None
    out["within_strata_higher"] = out["confounders"][rev[0]]["within_strata_higher"] if rev else None
    out["wording"] = "after adjusting for"
    return out


def check(result: dict) -> None:
    assert result["overall_higher"] == TRUTH["overall_higher"], result["crude"]
    assert result["reversal"] is True and result["confounder"] == TRUTH["confounder"], result
    assert result["within_strata_higher"] == TRUTH["within_strata_higher"], result
    std = result["confounders"]["deal_size"]["standardised"]
    assert std["B"] > std["A"], std
    assert len(result["confounders"]["deal_size"]["strata_kept"]) == 3


dataset = as_dataset(generate, TRUTH)

#: role -> column of the generated frame, for running the SKILL.md sql steps (avaloka.skills.sqlrun).
ROLES = {"outcome": "won", "dimension": "region", "segment": "deal_size", "unit_id": "opportunity_id"}
SQL_PARAMS: dict = {}


def _expect_overall(out, ref) -> None:
    rates = out.set_index("grp")["rate"]
    assert rates.idxmax() == ref["overall_higher"]
    assert all(abs(rates[g] - ref["crude"][g]) < 1e-9 for g in ref["crude"])


def _expect_stratified(out, ref) -> None:
    # within every stratum the other group is higher: the reversal
    wide = out.pivot(index="stratum", columns="grp", values="rate")
    assert (wide[ref["within_strata_higher"]] > wide[ref["overall_higher"]]).all()
    assert (out["n"] >= 30).all()


def _expect_standardised(out, ref) -> None:
    s = out.set_index("grp")["standardised_rate"]
    assert s.idxmax() == ref["within_strata_higher"]


SQL_EXPECT = {"overall": _expect_overall, "stratified": _expect_stratified, "standardised": _expect_standardised}
