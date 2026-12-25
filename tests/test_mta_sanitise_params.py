"""Model-written hyperparameters never cost the user a training run.

gpt-oss wrote ``max_features="auto"`` into a random-forest plan. scikit-learn
removed that value (1.1 for trees, 1.3 for forests and gradient boosting), the
fit raised InvalidParameterError, and the user was told training could not be
completed. The check now rides on the estimator's own declared constraints, so
any invalid value is handled the same way: a known legacy value is mapped to
what it meant, anything else is dropped so the default applies, and every
change is reported.
"""
from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("torch")
mlflow = pytest.importorskip("mlflow")

from sklearn.datasets import load_iris  # noqa: E402
from sklearn.ensemble import (ExtraTreesClassifier, GradientBoostingClassifier,  # noqa: E402
                              GradientBoostingRegressor, RandomForestClassifier,
                              RandomForestRegressor)
from sklearn.tree import DecisionTreeClassifier  # noqa: E402

from app.agents.mta_v2 import estimators  # noqa: E402


def sanitise(*args, **kwargs):
    return estimators.sanitise_estimator_params(*args, **kwargs)


@pytest.mark.parametrize("cls, is_clf, expected", [
    (RandomForestClassifier, True, "sqrt"),
    (RandomForestRegressor, False, 1.0),
    (ExtraTreesClassifier, True, "sqrt"),
    (DecisionTreeClassifier, True, "sqrt"),
    (GradientBoostingClassifier, True, "sqrt"),
    (GradientBoostingRegressor, False, 1.0),
])
def test_removed_auto_is_mapped_to_what_it_meant(cls, is_clf, expected):
    clean, notices = sanitise(cls, {"max_features": "auto"}, is_classification=is_clf)
    assert clean == {"max_features": expected}
    assert len(notices) == 1 and "max_features='auto'" in notices[0]
    cls(**clean).fit(*load_iris(return_X_y=True))      # scikit-learn accepts it


def test_an_unknown_value_is_dropped_and_reported_plainly():
    clean, notices = sanitise(RandomForestClassifier, {"max_features": "banana"})
    assert clean == {}
    assert notices == ["Ignored invalid parameter max_features='banana' for "
                       "RandomForestClassifier; used the default"]


def test_an_unknown_parameter_name_is_dropped():
    clean, notices = sanitise(RandomForestClassifier, {"n_estimators": 5, "flux": 3})
    assert clean == {"n_estimators": 5}
    assert len(notices) == 1 and "flux=3" in notices[0]


@pytest.mark.parametrize("value", [3, 0.5, "sqrt", "log2", None])
def test_valid_values_are_untouched_and_unreported(value):
    clean, notices = sanitise(RandomForestClassifier, {"max_features": value, "max_depth": 4})
    assert clean == {"max_features": value, "max_depth": 4}
    assert notices == []


def test_a_number_written_as_text_is_read_as_the_number_and_reported():
    clean, notices = sanitise(RandomForestClassifier, {"max_features": "0.5"})
    assert clean == {"max_features": 0.5} and len(notices) == 1


@pytest.mark.parametrize("algorithm, model_type", [
    ("random_forest", "classification"), ("random_forest", "regression"),
    ("gradient_boosting", "classification"), ("linear", "regression"),
])
def test_build_estimator_survives_bad_values_and_reports_them(algorithm, model_type):
    notices: list = []
    est = estimators.build_estimator(
        algorithm, model_type,
        {"max_features": "auto", "max_depth": "banana", "alphas": "banana"}, notices)
    X, y = load_iris(return_X_y=True)
    est.fit(X, y)
    if algorithm == "random_forest":
        assert any("max_features" in n for n in notices)
        assert any("max_depth" in n for n in notices)


def _iris_csv(path):
    X, y = load_iris(return_X_y=True)
    df = pd.DataFrame(X, columns=["sl", "sw", "pl", "pw"])
    df["species"] = y
    df.to_csv(path, index=False)
    return ["sl", "sw", "pl", "pw"]


def test_a_full_training_run_with_the_bad_plan_completes_and_says_so(tmp_path, monkeypatch):
    """The failing case from the field: the plan gpt-oss wrote, driven through
    training_main (what LocalTrainer runs) and the reply the user reads."""
    from app.agents.mta_v2.agent import ModelTrainingAgent
    from app.agents.mta_v2.local_trainer import setup_mlflow, training_main

    for var in ("MLFLOW_TRACKING_URI", "MLFLOW_BACKEND_STORE_URI", "MLFLOW_DEFAULT_ARTIFACT_ROOT"):
        monkeypatch.delenv(var, raising=False)
    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path / 'mlflow.db'}")
    monkeypatch.setenv("MLFLOW_EXPERIMENT_NAME", "sanitise")
    monkeypatch.chdir(tmp_path)
    setup_mlflow()
    features = _iris_csv(tmp_path / "iris.csv")
    result = training_main(
        data_uri=str(tmp_path / "iris.csv"), model_type="classification",
        target_col="species", feature_cols=features, algorithm="random_forest",
        extra_hyperparameters={"n_estimators": 10, "max_features": "auto"},
        build_model_card=False,
    )
    assert result["final_accuracy"] > 0.8
    expected = ("Replaced removed value max_features='auto' for RandomForestClassifier "
                "with 'sqrt', which means the same")
    assert result["parameter_notices"] == [expected]

    run = mlflow.tracking.MlflowClient().get_run(result["mlflow_run_id"])
    assert run.data.params["hp_max_features"] == "sqrt"      # the value it trained with
    assert "max_features='auto'" in run.data.params["parameter_notices"]

    agent = ModelTrainingAgent.__new__(ModelTrainingAgent)
    report = agent._format_training_result_report(result, True)
    assert expected in report
