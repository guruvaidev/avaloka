"""A batch (Ray) run whose main(df) returns a count, a dict or a Series still reports it.

Owner report: a count-only question on a large file finished on the cluster with
"No output came". The batch script kept a result only when it was a frame.
"""
import pandas as pd
import pytest

from app.agents import execution_agent as ea

ORIGINAL = pd.DataFrame({"a": [1, 2, 3]})


def _normaliser():
    ns = {}
    exec(ea._RAY_RESULT_NORMALISER, ns)  # noqa: S102 - the snippet the batch script embeds
    return ns["_avaloka_as_frame"]


@pytest.mark.parametrize("result,cols,rows", [
    (12_700_000, ["value"], 1),
    (3.5, ["value"], 1),
    ({"rows": 7, "cols": 2}, ["rows", "cols"], 1),
    ({"k": [1, 2]}, ["k"], 2),
    ([{"x": 1}, {"x": 2}], ["x"], 2),
    ([1, 2, 3], ["value"], 3),
    (pd.Series({"a": 1, "b": 2}, name="n"), ["index", "n"], 2),
])
def test_aggregate_only_results_become_a_frame(result, cols, rows):
    out = _normaliser()(result, ORIGINAL)
    assert isinstance(out, pd.DataFrame)
    assert list(out.columns) == cols and len(out) == rows


def test_frames_and_none_are_unchanged():
    f = _normaliser()
    assert f(ORIGINAL, ORIGINAL) is ORIGINAL
    assert f(None, ORIGINAL) is ORIGINAL


def test_the_footer_compiles_and_normalises_main_s_result():
    footer = ea._build_ray_footer("gs://bucket/data.csv")
    compile(footer, "<ray-footer>", "exec")
    assert "df = _avaloka_as_frame(_avaloka_res, df)" in footer
    assert footer.index("def _avaloka_as_frame") < footer.index("_avaloka_res = globals()['main'](df)")
