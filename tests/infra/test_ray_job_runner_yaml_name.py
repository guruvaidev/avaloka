"""CodeQL py/redos on _extract_rayjob_name_from_yaml (ray_job_runner.py:317/320, 1.0.1).

The DOTALL regex it replaced went exponential on a run of blank indented lines
after ``metadata:`` (14 lines: 0.5 s; 18: minutes). The line scan must read the
same manifests the same way and finish the adversarial text in linear time.
"""
from __future__ import annotations

import time

from app.infra.ray_job_runner import _extract_rayjob_name_from_yaml

BUDGET_S = 0.2

RAYJOB = """\
apiVersion: ray.io/v1
kind: RayJob
metadata:
  name: analysis-abc-123.v2
  namespace: avaloka
  labels:
    app: avaloka
spec:
  entrypoint: python run.py
  rayClusterSpec:
    headGroupSpec:
      template:
        spec:
          containers:
            - name: ray-head
"""

CONFIGMAP = """\
apiVersion: v1
kind: ConfigMap
metadata:
  name: job-config
data:
  x: "1"
"""


def test_single_rayjob():
    assert _extract_rayjob_name_from_yaml(RAYJOB) == "analysis-abc-123.v2"


def test_multi_doc_prefers_the_rayjob_over_an_earlier_configmap():
    assert _extract_rayjob_name_from_yaml(CONFIGMAP + "---\n" + RAYJOB) == "analysis-abc-123.v2"


def test_without_kind_rayjob_falls_back_to_the_first_metadata_name():
    assert _extract_rayjob_name_from_yaml(CONFIGMAP) == "job-config"


def test_indented_kind_and_crlf():
    text = RAYJOB.replace("\n", "\r\n").replace("kind: RayJob", "  kind:  RayJob  ")
    assert _extract_rayjob_name_from_yaml(text) == "analysis-abc-123.v2"


def test_nothing_to_find():
    assert _extract_rayjob_name_from_yaml("") is None
    assert _extract_rayjob_name_from_yaml(None) is None
    assert _extract_rayjob_name_from_yaml("kind: RayJob\nspec: {}\n") is None
    assert _extract_rayjob_name_from_yaml("metadata:\n  labels:\n    a: b\n") is None


def test_blank_indented_lines_are_linear():
    for text in ("metadata:\n" + " \n" * 25_000, "metadata:\n " + "\n " * 25_000):
        t0 = time.perf_counter()
        assert _extract_rayjob_name_from_yaml(text) is None
        assert time.perf_counter() - t0 < BUDGET_S


def test_many_blank_lines_before_kind_are_linear():
    text = "\n" * 50_000 + RAYJOB
    t0 = time.perf_counter()
    assert _extract_rayjob_name_from_yaml(text) == "analysis-abc-123.v2"
    assert time.perf_counter() - t0 < BUDGET_S
