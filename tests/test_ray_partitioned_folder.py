"""The batch Ray script reads a partitioned folder (<folder>/**/*.parquet).

The generated script is run here, on a local folder, with Ray replaced by
in-process calls.
"""

from __future__ import annotations

import json
import sys
import types

import pandas as pd
import pytest

from app.agents import execution_agent as ex


@pytest.fixture
def inline_ray(monkeypatch):
    def remote(**_):
        return lambda fn: types.SimpleNamespace(remote=fn)

    ray = types.ModuleType("ray")
    ray.remote = remote
    ray.init = lambda **_: None
    ray.get = lambda futures: futures
    ray.nodes = lambda: [{"Alive": True, "Resources": {"CPU": 2}, "NodeManagerAddress": "n1"}]
    ray.cluster_resources = lambda: {}
    util = types.ModuleType("ray.util")
    util.get_node_ip_address = lambda: "n1"
    monkeypatch.setitem(sys.modules, "ray", ray)
    monkeypatch.setitem(sys.modules, "ray.util", util)


def test_the_script_reads_every_partition_with_its_columns(tmp_path, inline_ray):
    root = tmp_path / "table"
    for year, extra in ((2024, {}), (2025, {"channel": ["web"] * 3})):
        part = root / f"year={year}"
        part.mkdir(parents=True)
        pd.DataFrame({"amount": [1, 2, 3], **extra}).to_parquet(part / "part-0.parquet")
    (root / "_temporary").mkdir()
    pd.DataFrame({"amount": [999]}).to_parquet(root / "_temporary" / "half.parquet")

    uri = f"file://{root}/**/*.parquet"
    out = tmp_path / "artifact.json"
    script = (ex._build_ray_wrapper(uri, str(out), "")
              + "\ndef main(df):\n    return df.sort_values(['year', 'amount'])\n"
              + ex._build_ray_footer(uri))
    exec(compile(script, "job.py", "exec"), {})

    artifact = json.loads(out.read_text())
    assert artifact["metrics"]["rows_total"] == artifact["metrics"]["rows_used"] == 6
    assert artifact["output_columns"] == ["amount", "year", "channel"]
    assert [r["year"] for r in artifact["output_rows"]] == [2024] * 3 + [2025] * 3


@pytest.mark.parametrize("uri,expected", [
    ("s3://b/t/**/*.parquet", "s3://b/t"),
    ("s3://b/t/*.parquet", "s3://b/t"),
    ("s3://b/t/file.csv", "s3://b/t"),
])
def test_results_are_written_beside_the_folder(uri, expected):
    assert ex._dir_of_uri(uri) == expected
