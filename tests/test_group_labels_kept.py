"""A groupby result keeps its group names: every consumer of a result drops the index."""
import subprocess
import sys

import pandas as pd

from app.agents.execution_agent import _RAY_RESULT_NORMALISER, _build_local_main_harness
from app.agents.main_frames import keep_labels
from app.executor.sample import run_main_on_sample

CODE = """import pandas as pd

def main(df):
    return df.groupby('region')['revenue'].mean().to_frame(name='average_revenue')
"""
FRAME = pd.DataFrame({"region": ["north", "south", "north"], "revenue": [1.0, 5.0, 3.0]})
EXPECTED = [{"region": "north", "average_revenue": 2.0}, {"region": "south", "average_revenue": 5.0}]


def test_the_sample_run_names_the_groups():
    out = run_main_on_sample(CODE, FRAME)
    assert out["execution_error"] is None
    assert out["execution_output_data"] == EXPECTED


def test_the_local_run_names_the_groups(tmp_path):
    source, result = tmp_path / "in.csv", tmp_path / "out.csv"
    FRAME.to_csv(source, index=False)
    script = tmp_path / "run.py"
    script.write_text("import pandas as pd\n" + CODE + "read_input_frame = lambda p, r, **k: pd.read_csv(p)\n_avaloka_read_csv = read_csv_best_effort = pd.read_csv\n"
                      + _build_local_main_harness(str(source), str(result)), encoding="utf-8")
    subprocess.run([sys.executable, str(script)], check=True, cwd=tmp_path)
    assert pd.read_csv(result).to_dict(orient="records") == EXPECTED


def test_the_ray_normaliser_names_the_groups():
    scope: dict = {}
    exec(_RAY_RESULT_NORMALISER, scope)
    out = scope["_avaloka_as_frame"](FRAME.groupby("region")["revenue"].mean().to_frame(), FRAME)
    assert list(out.columns) == ["region", "revenue"]


def test_what_is_and_is_not_a_label():
    assert list(keep_labels(FRAME.describe()).columns) == ["index", "revenue"]  # count, mean, ...
    for positional in (FRAME, FRAME.sort_values("revenue"), FRAME[FRAME.revenue > 1]):
        assert keep_labels(positional) is positional
    clash = FRAME.set_index("region", drop=False)
    assert keep_labels(clash) is clash
