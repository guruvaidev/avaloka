"""A Ray script that only prints keeps what it printed (it used to be lost)."""
import contextlib
import io

import pandas as pd

from app.agents import execution_agent as ea


def _run(user_code, df=None, footer_noise=""):
    """The pieces the script is assembled from, run in order on a toy frame."""
    ns = {"df": pd.DataFrame({"a": [1, 2, 3]}) if df is None else df}
    script = "\n".join([ea._RAY_CAPTURE_START, user_code, ea._RAY_CAPTURE_END, footer_noise,
                        ea._RAY_RESULT_NORMALISER, ea._RAY_CALL_MAIN])
    with contextlib.redirect_stdout(io.StringIO()) as real:
        exec(script, ns)  # noqa: S102 - the snippets the Ray script embeds
        print("after", end="")
    return ns, real.getvalue()


def test_main_that_only_prints_keeps_the_output_and_does_not_echo_the_input():
    ns, log = _run("def main(df):\n    print('rows =', len(df))")
    assert "rows = 3" in ns["_avaloka_printed_output"]
    assert ns["df"] is None
    assert "rows = 3" in log and log.endswith("after"), "the job log and stdout are untouched"


def test_a_module_level_print_without_main_is_kept():
    ns, _ = _run("print('total', df['a'].sum())")
    assert "total 6" in ns["_avaloka_printed_output"]


def test_a_returned_result_is_the_answer_and_debug_prints_are_not():
    ns, _ = _run("def main(df):\n    print('debug')\n    return df.head(1)")
    assert ns["_avaloka_printed_output"] == "" and len(ns["df"]) == 1


def test_the_reply_shows_printed_output():
    assert "rows = 3" in ea.artifact_printed_text({"printed_output": "rows = 3\n"})
    assert ea.artifact_printed_text({}) == ""


def test_both_footers_use_the_capture():
    for footer in (ea._build_ray_footer("gs://b/x.csv"), ea._build_interactive_sample_footer()):
        compile(footer, "<footer>", "exec")
        assert "printed_output" in footer and "_avaloka_start_capture()" in footer


def test_the_scripts_own_progress_lines_are_not_the_answer():
    ns, _ = _run("def main(df):\n    return None", footer_noise="print('Submitted 4 partitions')")
    assert ns["_avaloka_printed_output"] == ""
    footer = ea._build_ray_footer("gs://b/x.csv")
    assert footer.index("_avaloka_stop_capture(_avaloka_tee)") < footer.index("partition_results")
