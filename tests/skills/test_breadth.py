"""The breadth catalogue: every ready skill's reference method recovers its planted
truth and matches its golden; generators are deterministic; the library primitives
a skill names import; topics and public datasets come from the checked lists; and the
rendered docs are current. ``test_catalog.py`` (the schema's own tests) covers parsing,
tree position and ready/planned consistency for the same files."""

from __future__ import annotations

import json
from importlib import import_module
from pathlib import Path

import pandas as pd
import pytest

from avaloka.skills import catalog, primitives
from avaloka.skills.schema import SKILLS_ROOT, discover, load_skill, resolve

GOLDEN = Path(__file__).parent / "golden"
PATHS = discover(SKILLS_ROOT)
ALL = [load_skill(p) for p in PATHS]
#: The breadth skills: those with a generator on disk. The deep six are planned with
#: generators still to come; test_catalog.py reports them as xfail.
SKILLS = [s for s in ALL if resolve(s).generator_resolved]
IDS = [s.id for s in SKILLS]
READY = [s for s in SKILLS if s.status == "ready"]
READY_IDS = [s.id for s in READY]
IMPLEMENTED = sorted(k for k, v in primitives.PRIMITIVES.items() if v.status == "implemented")


def _module(skill):
    return import_module(skill.dataset.generator.partition(":")[0])


def test_catalogue_size_and_unique_names():
    assert len(SKILLS) >= 100
    assert len({s.name for s in ALL}) == len(ALL)


@pytest.mark.parametrize("pid", IMPLEMENTED)
def test_implemented_primitive_imports(pid):
    assert primitives.PRIMITIVES[pid].resolve(), f"{pid} is implemented but does not import"


@pytest.mark.parametrize("skill", SKILLS, ids=IDS)
def test_generator_is_deterministic_and_seed_sensitive(skill):
    mod = _module(skill)
    frame = mod.generate(skill.dataset.seed)
    assert isinstance(frame, pd.DataFrame) and len(frame) > 0
    pd.testing.assert_frame_equal(frame, mod.generate(skill.dataset.seed))
    assert not mod.generate(skill.dataset.seed + 1).equals(frame), "a different seed must give different data"
    assert set(mod.TRUTH) == {t.id for t in skill.dataset.planted_truth}


@pytest.mark.parametrize("skill", READY, ids=READY_IDS)
def test_ready_skill_recovers_planted_truth(skill):
    mod = _module(skill)
    assert hasattr(mod, "reference") and hasattr(mod, "check"), "a ready skill needs reference() and check()"
    mod.check(mod.reference(mod.generate(skill.dataset.seed)))


@pytest.mark.parametrize("skill", READY, ids=READY_IDS)
def test_ready_skill_matches_its_golden(skill):
    """The golden is the reference result at the seed, so a silent change in a
    method (a threshold, a test choice) shows up as a diff, not only as a still-passing check()."""
    mod = _module(skill)
    expected = catalog.load_golden(GOLDEN / skill.domain / skill.name / "expected.json")
    assert expected["truth"] == mod.TRUTH
    got = catalog.jsonable(mod.reference(mod.generate(skill.dataset.seed)))
    bad = catalog.golden_mismatches(expected["reference"], got, expected.get("tolerances", {}),
                                    ranges=expected.get("ranges"))
    assert not bad, "reference() changed; regenerate the golden if the change is intended: " + "; ".join(bad)


TOLERATED = [p for p in sorted(GOLDEN.glob("*/*/expected.json")) if "tolerances" in json.loads(p.read_text())]


#: The one field allowed a tolerance above 1e-4: a random forest's cross-validated score,
#: whose recorded spread between macOS and Linux is 5e-4 (mean) and 2.1e-3 (std).
LOOSE = {("ml", "model-family-comparison"): {"cv_auc.random_forest": 3e-3}}


def test_tolerances_are_few_tight_and_on_floats_only():
    """Five goldens with a tolerance: the iterative fits at rtol <= 1e-4, and the one random
    forest field named in LOOSE at its measured spread, nothing else."""
    assert len(TOLERATED) == 5, [str(p) for p in TOLERATED]
    for p in TOLERATED:
        g = catalog.load_golden(p)
        loose = LOOSE.get((p.parent.parent.name, p.parent.name))
        if loose is None:
            assert all(0 < r <= 1e-4 for r in g["tolerances"].values()), (p, g["tolerances"])
        else:
            assert g["tolerances"] == loose, (p, g["tolerances"])
        assert g["tolerance_reason"]


@pytest.mark.parametrize("path", TOLERATED, ids=[f"{p.parent.parent.name}/{p.parent.name}" for p in TOLERATED])
def test_tolerated_golden_still_bites_at_one_percent(path):
    """Perturb each tolerated field by 1% and the compare must fail, on every platform."""
    g = catalog.load_golden(path)
    for field in g["tolerances"]:
        perturbed = json.loads(json.dumps(g["reference"]))
        parts = field.split(".")
        target = perturbed
        for k in parts[:-1]:
            target = target[k]
        v = target[parts[-1]]
        target[parts[-1]] = [x * 1.01 for x in v] if isinstance(v, list) else v * 1.01
        assert catalog.golden_mismatches(g["reference"], perturbed, g["tolerances"]), f"{path}: {field} did not bite"


@pytest.mark.parametrize("bad", [
    {"origins": 1e-5},                       # int
    {"winner": 1e-5},                        # str
    {"nowhere": 1e-5},                       # unknown field
    {"median_mase.ets": 1e-2},               # too loose
    {"median_mase.ets": 6e-3},               # still too loose
])
def test_golden_loader_refuses_tolerance_off_floats(tmp_path, bad):
    src = catalog.load_golden(GOLDEN / "time_series" / "forecast-backtest" / "expected.json")
    src["tolerances"] = bad
    p = tmp_path / "expected.json"; p.write_text(json.dumps(src))
    with pytest.raises(catalog.GoldenError):
        catalog.load_golden(p)


RANGED = [p for p in sorted(GOLDEN.glob("*/*/expected.json")) if "ranges" in json.loads(p.read_text())]
FORECAST = GOLDEN / "time_series" / "forecast-with-intervals" / "expected.json"


def _mismatches(golden, got):
    return catalog.golden_mismatches(golden["reference"], got, golden.get("tolerances", {}),
                                     ranges=golden.get("ranges"))


def test_ranges_are_few_and_bite_at_one_percent():
    """One golden has a range; 1% either side of its recorded value fails the compare."""
    assert RANGED == [FORECAST]
    g = catalog.load_golden(FORECAST)
    assert g["range_reason"] and sorted(g["ranges"]) == ["calibration_mae", "interval_width"]
    for field, bounds in g["ranges"].items():
        for factor in (0.99, 1.01):
            got = dict(g["reference"], **{field: g["reference"][field] * factor})
            assert _mismatches(g, got), f"{field} x {factor} did not bite"
        for edge in bounds:
            assert not _mismatches(g, dict(g["reference"], **{field: edge}))
        assert _mismatches(g, dict(g["reference"], **{field: float("nan")}))


@pytest.mark.parametrize("bad", [
    {"horizon": [5.0, 7.0]},                       # int
    {"nowhere": [1.0, 2.0]},                       # unknown field
    {"interval_width": [61.82, 62.44]},            # too loose
    {"interval_width": [62.128, 62.135]},          # upper side alone too far, average within the cap
    {"interval_width": [62.12, 62.129]},           # lower side alone too far, average within the cap
    {"interval_width": [62.129, 62.13]},           # does not hold the recorded value
    {"interval_width": [62.134, 62.123]},          # reversed
    {"interval_width": [62.123]},                  # not a pair
])
def test_golden_loader_refuses_a_bad_range(tmp_path, bad):
    src = catalog.load_golden(FORECAST)
    src["ranges"] = bad
    p = tmp_path / "expected.json"; p.write_text(json.dumps(src))
    with pytest.raises(catalog.GoldenError):
        catalog.load_golden(p)


def _holt_winters(**changes):
    """A stand-in for the forecast reference's ``_fit`` with the model changed."""
    from statsmodels.tsa.holtwinters import ExponentialSmoothing

    from avaloka.skills.datasets import forecast_with_intervals as mod

    kwargs = {"trend": "add", "seasonal": "add", "seasonal_periods": mod.PERIOD,
              "initialization_method": "heuristic", **changes}
    if kwargs["seasonal"] is None:
        del kwargs["seasonal_periods"]
    weights = {k: v for k, v in mod.SMOOTHING.items()
               if not (k == "smoothing_seasonal" and kwargs["seasonal"] is None)
               and not (k == "smoothing_trend" and kwargs["trend"] is None)}
    return lambda train: ExponentialSmoothing(train, **kwargs).fit(**weights, optimized=False)


def _in_sample_calibration(train):
    """Wrong on purpose: fitted values of one fit on all of train, not a backtest."""
    from avaloka.skills.datasets import forecast_with_intervals as mod

    n = mod.CALIBRATION
    return train.iloc[-n:].to_numpy(), mod._fit(train).fittedvalues.iloc[-n:].to_numpy()


@pytest.mark.parametrize("name,value", [
    ("_fit", {"seasonal": None}),
    ("_fit", {"trend": None}),
    ("_fit", {"seasonal": "mul"}),
    ("_fit", {"seasonal_periods": 6}),
    ("_fit", {"initialization_method": "legacy-heuristic"}),
    ("SMOOTHING", {"smoothing_level": 0.3, "smoothing_trend": 0.05, "smoothing_seasonal": 0.1}),
    ("HORIZON", 3),
    ("HORIZON", 9),
    ("TARGET_COVERAGE", 0.8),
    ("TARGET_COVERAGE", 0.5),
    ("CALIBRATION", 6),
    ("CALIBRATION", 9),
    ("CALIBRATION", 11),
    ("CALIBRATION", 13),
    ("CALIBRATION", 18),
    ("CALIBRATION", 24),
    ("_calibration", _in_sample_calibration),
], ids=["no-season", "no-trend", "multiplicative-season", "period-6", "other-initial-states",
        "other-level-weight", "horizon-3", "horizon-9", "interval-80", "interval-50", "calibration-6",
        "calibration-9", "calibration-11", "calibration-13", "calibration-18", "calibration-24",
        "in-sample-residuals"])
def test_forecast_golden_rejects_a_wrong_forecast(monkeypatch, name, value):
    from avaloka.skills.datasets import forecast_with_intervals as mod

    golden = catalog.load_golden(FORECAST)
    monkeypatch.setattr(mod, name, _holt_winters(**value) if name == "_fit" else value)
    got = catalog.jsonable(mod.reference(mod.generate(mod.SEED)))
    assert _mismatches(golden, got), f"{name}={value} passed the golden: {got}"


def test_forecast_interval_is_calibrated_as_documented(monkeypatch):
    """What the golden cannot see. With 12 residuals the 80%, 85%, 88% and 90% intervals
    are the same numbers, so the level is checked where it is passed in, with the
    residuals: the last 12 training months, each forecast from the months before it."""
    import numpy as np

    from avaloka.skills.datasets import forecast_with_intervals as mod

    calls = []
    real = mod.split_conformal_regression

    def spy(cal_y, cal_pred, point, **kwargs):
        calls.append((np.asarray(cal_y), np.asarray(cal_pred), kwargs["target_coverage"]))
        return real(cal_y, cal_pred, point, **kwargs)

    monkeypatch.setattr(mod, "split_conformal_regression", spy)
    frame = mod.generate(mod.SEED)
    result = mod.reference(frame)
    (cal_y, cal_pred, level), = calls
    assert level == result["target_coverage"] == 0.9
    train = frame.set_index("month")["signups"].asfreq("MS").iloc[:-mod.HORIZON]
    cuts = range(len(train) - 12, len(train))
    np.testing.assert_array_equal(cal_y, train.iloc[-12:].to_numpy())
    np.testing.assert_allclose(cal_pred, [mod._fit(train.iloc[:c]).forecast(1).iloc[0] for c in cuts], rtol=1e-9)


def test_forecast_interval_uses_the_size_of_a_residual_not_its_sign():
    """Mirroring the series (C - y) negates every residual of an additive model, so the
    width must not move. The golden alone misses a signed maximum: at the seed the
    largest residual happens to be positive."""
    from avaloka.skills.datasets import forecast_with_intervals as mod

    frame = mod.generate(mod.SEED)
    base = mod.reference(frame)
    mirrored = mod.reference(frame.assign(signups=2000.0 - frame["signups"]))
    for key in ("interval_width", "calibration_mae"):
        assert mirrored[key] == pytest.approx(base[key], rel=1e-9), key


FAMILY = GOLDEN / "ml" / "model-family-comparison" / "expected.json"
EXPLAIN = GOLDEN / "ml" / "model-explainability" / "expected.json"


def _forest(**changes):
    from sklearn.ensemble import RandomForestClassifier

    from avaloka.skills.datasets import model_family_comparison as mod

    def families():
        kwargs = {"n_estimators": 60, "random_state": mod.SEED, "n_jobs": 1, **changes}
        return {**real_families(), "random_forest": RandomForestClassifier(**kwargs)}

    real_families = mod.families
    return families


@pytest.mark.parametrize("changes", [
    {"n_estimators": 61}, {"n_estimators": 100}, {"n_estimators": 40}, {"random_state": 1},
    {"max_features": None}, {"min_samples_leaf": 2}, {"max_depth": 8}, {"criterion": "entropy"},
], ids=["61-trees", "100-trees", "40-trees", "other-seed", "all-features", "leaf-2", "depth-8", "entropy"])
def test_family_golden_rejects_a_changed_forest(monkeypatch, changes):
    """The random forest's scores carry a tolerance sized to the platform spread; any change
    to the forest itself must still land outside it."""
    from avaloka.skills.datasets import model_family_comparison as mod

    golden = catalog.load_golden(FAMILY)
    monkeypatch.setattr(mod, "families", _forest(**changes))
    got = catalog.jsonable(mod.reference(mod.generate(mod.SEED)))
    assert _mismatches(golden, got), f"{changes} passed the golden: {got['cv_auc']}"


def test_family_golden_rejects_a_changed_comparison(monkeypatch):
    """Not only the forest: a different fold count or a dropped feature moves the exact fields."""
    from avaloka.skills.datasets import model_family_comparison as mod

    golden = catalog.load_golden(FAMILY)
    frame = mod.generate(mod.SEED)
    got = catalog.jsonable(mod.reference(frame.drop(columns=["discount_z"])))
    assert _mismatches(golden, got)


@pytest.mark.parametrize("name,value", [("PD_PERCENTILES", (10, 90)), ("PD_PERCENTILES", (1, 99)), ("PD_POINTS", 10)],
                         ids=["percentiles-10-90", "percentiles-1-99", "10-points"])
def test_explainability_golden_rejects_a_changed_partial_dependence(monkeypatch, name, value):
    from avaloka.skills.datasets import model_explainability as mod

    golden = catalog.load_golden(EXPLAIN)
    monkeypatch.setattr(mod, name, value)
    got = catalog.jsonable(mod.reference(mod.generate(mod.SEED)))
    assert _mismatches(golden, got), f"{name}={value} passed the golden: {got['x1_pd_slope']}"


def test_explainability_partial_dependence_is_the_documented_definition():
    """The mean prediction over the holdout with x1 set to each of 20 values between its 5th
    and 95th percentile, written out so the recorded slope does not depend on which
    scikit-learn release was installed (its own grid rule changed between 1.9 and 1.10)."""
    import numpy as np
    from sklearn.ensemble import HistGradientBoostingRegressor
    from sklearn.inspection import partial_dependence

    from avaloka.skills.datasets import model_explainability as mod

    frame = mod.generate(mod.SEED)
    model = HistGradientBoostingRegressor(max_iter=20, random_state=0).fit(frame[["x1", "x2", "x3"]], frame["y"])
    X = frame[["x1", "x2", "x3"]].iloc[:500]
    grid, avg = mod._partial_dependence(model, X, "x1")
    assert len(grid) == 20 and grid[0] == pytest.approx(np.percentile(X["x1"], 5)) and grid[-1] == pytest.approx(np.percentile(X["x1"], 95))
    # the averaging is scikit-learn's brute-force one, whatever grid this release builds
    brute = partial_dependence(model, X, ["x1"], method="brute", grid_resolution=20)
    theirs = brute["grid_values"][0]
    by_hand = [model.predict(X.assign(x1=v)).mean() for v in theirs]
    np.testing.assert_allclose(by_hand, brute["average"][0], rtol=1e-9)
    assert avg.shape == (20,) and np.isfinite(avg).all() and np.ptp(avg) > 0


def test_statsmodels_pin_is_the_same_in_both_places():
    """The goldens record statsmodels numbers: requirements.txt and the recipes extra agree."""
    import re
    import tomllib

    root = Path(__file__).resolve().parents[2]
    pin = re.compile(r"^statsmodels==([0-9][0-9.]*)\s*$", re.M)
    required = pin.findall((root / "requirements.txt").read_text(encoding="utf-8"))
    extra = tomllib.loads((root / "pyproject.toml").read_text(encoding="utf-8"))
    recipes = [s for s in extra["project"]["optional-dependencies"]["recipes"] if s.startswith("statsmodels")]
    assert len(required) == 1, "requirements.txt must pin statsmodels exactly, once"
    assert recipes == [f"statsmodels=={required[0]}"]


def test_forecast_does_not_move_with_floating_point_noise():
    """The platform problem, made local: a 1e-10 relative change in the data must
    leave the result where it was. With estimated parameters the width moved by 9%."""
    import numpy as np

    from avaloka.skills.datasets import forecast_with_intervals as mod

    frame = mod.generate(mod.SEED)
    base = mod.reference(frame)
    rng = np.random.default_rng(0)
    for _ in range(10):
        noisy = frame.assign(signups=frame["signups"] * (1 + 1e-10 * rng.standard_normal(len(frame))))
        got = mod.reference(noisy)
        for key in ("interval_width", "calibration_mae", "holdout_mape"):
            assert got[key] == pytest.approx(base[key], rel=1e-7), key


@pytest.mark.parametrize("skill", [s for s in SKILLS if s.status == "planned"],
                         ids=[s.id for s in SKILLS if s.status == "planned"])
def test_planned_skill_names_what_is_missing(skill):
    missing = [s.target for s in skill.steps if s.kind == "primitive" and primitives.PRIMITIVES[s.target].status == "planned"]
    assert missing, f"{skill.id} is planned but names no planned primitive"


def test_references_are_topics_from_the_course_list():
    topics = catalog.load_topics()
    for s in SKILLS:                                  # the deep six cite their design's topics
        missing = [r for r in s.references if r not in topics]
        assert not missing, f"{s.id}: references not in docs/skills/TOPICS.md: {missing}"


def test_public_datasets_are_from_the_verified_list():
    verified = catalog.load_public_datasets()
    for s in SKILLS:
        for p in s.dataset.public:
            assert p.name in verified, f"{s.id}: {p.name!r} is not in PUBLIC_DATASETS.md"
            v = verified[p.name]
            assert (p.url, p.spdx, p.attribution) == (v["url"], v["spdx"], v["attribution"]), f"{s.id}: {p.name} differs"


def test_every_check_carries_a_guard_sentence():
    for s in SKILLS:
        bare = [c for c in s.checks if c not in s.guards]
        assert not bare, f"{s.id}: checks without a guard sentence {bare}"


def test_deep_skill_neighbours_name_the_deep_skill():
    """The breadth skills that sit next to a deep skill say when to use it instead."""
    expectations = {
        "statistics/univariate-outliers": "anomaly-iforest", "time_series/sensor-stream-anomalies": "anomaly-iforest",
        "finance/expense-anomalies": "anomaly-iforest", "time_series/forecast-with-intervals": "demand-forecast",
        "time_series/intermittent-demand": "demand-forecast", "operations/safety-stock": "demand-forecast",
        "hr/attrition-drivers": "churn", "customer/repeat-purchase": "churn", "risk/credit-scorecard": "fraud",
        "finance/budget-variance-drivers": "pnl-ledger", "finance/kpi-tie-out": "pnl-ledger",
        "adtech/bid-landscape-floor": "adtech-supply-demand",
    }
    by_id = {s.id: s for s in SKILLS}
    for sid, deep in expectations.items():
        body = " ".join(by_id[sid].sections.values()).replace("_", "-")
        assert deep in body, f"{sid} does not point at the deep skill {deep}"


def test_catalog_and_backlog_docs_are_current():
    docs = catalog.DOCS
    assert catalog.render_catalog(ALL) in (docs / "CATALOG.md").read_text()
    assert catalog.render_backlog(ALL) in (docs / "BACKLOG.md").read_text()
