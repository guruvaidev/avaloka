"""A plan that asks for a GPU on a machine without one trains on CPU and says so."""
from __future__ import annotations

import pytest

torch = pytest.importorskip("torch")
agent_module = pytest.importorskip("app.agents.mta_v2.agent")
local_trainer = pytest.importorskip("app.agents.mta_v2.local_trainer")


def test_the_run_report_carries_the_note():
    result = {"model_type": "classification", "mlflow_run_id": "r1", "final_accuracy": 0.9,
              "final_f1_score": 0.9, "final_val_loss": 0.1, "device_note": local_trainer.NO_GPU_NOTE}
    report = agent_module.ModelTrainingAgent._format_training_result_report(None, result, True)
    assert "* **Device:** " + local_trainer.NO_GPU_NOTE in report


def test_a_run_without_the_note_has_no_device_line():
    result = {"model_type": "classification", "mlflow_run_id": "r1", "final_accuracy": 0.9}
    report = agent_module.ModelTrainingAgent._format_training_result_report(None, result, True)
    assert "**Device:**" not in report


def test_a_gpu_request_without_cuda_is_resolved_to_cpu(tmp_path, monkeypatch, caplog):
    import pandas as pd

    monkeypatch.setenv("MLFLOW_TRACKING_URI", f"sqlite:///{tmp_path / 'mlflow.db'}")
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(torch.cuda, "is_available", lambda: False)
    data = tmp_path / "train.csv"
    pd.DataFrame({"a": range(80), "b": [i % 7 for i in range(80)],
                  "y": [int(i % 7 > 3) for i in range(80)]}).to_csv(data, index=False)

    with caplog.at_level("WARNING"):
        out = local_trainer.training_main(
            task_id="t", user_id="u", session_id="s", data_uri=str(data),
            model_type="binary_classification", target_col="y", feature_cols=["a", "b"],
            class_names=["0", "1"], epochs=1, use_gpu=True, model_name="m", cv_folds=0,
            build_model_card=False)

    assert out["device_note"] == local_trainer.NO_GPU_NOTE
    assert local_trainer.NO_GPU_NOTE in caplog.text
