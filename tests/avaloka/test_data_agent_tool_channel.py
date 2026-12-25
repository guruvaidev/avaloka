"""The data agent's tool channel: what the model writes is what runs, and what it
reads back says how much there was. All fixtures here are synthetic."""
import json
import subprocess
import sys

import pytest

from avaloka.data_agent import tool_channel as tc


def _run(tmp_path, code, env=None):
    script = tc.build_exec_script(code, tc.write_env(tmp_path, env or {}))
    proc = subprocess.run([sys.executable, "-c", script], cwd=tmp_path, capture_output=True, text=True)
    return proc.returncode, proc.stdout, proc.stderr


@pytest.mark.parametrize("code,expected", [
    ('import re\nprint("__RESULT__:")\nimport json\nprint(json.dumps(re.findall(r"\\bab\\b", "ab abc ab")))', ["ab", "ab"]),
    ('import json\ns = "line1\\nline2"\nprint("__RESULT__:")\nprint(json.dumps(s.splitlines()))', ["line1", "line2"]),
    ('import json\ndoc = """triple quoted"""\nprint("__RESULT__:")\nprint(json.dumps(doc))', "triple quoted"),
])
def test_code_runs_exactly_as_written(tmp_path, code, expected):
    rc, out, err = _run(tmp_path, code)
    assert rc == 0, err
    assert tc.parse_exec_output(out) == expected


def test_a_large_result_is_bound_as_the_rows_not_a_path(tmp_path):
    rows = [{"id": i, "t": "x" * 100} for i in range(3000)]  # well over 100 KB
    code = 'import json\nprint("__RESULT__:")\nprint(json.dumps([type(r).__name__, len(r), r[-1]["id"]]))'.replace("r)", "rows)").replace("r[-1]", "rows[-1]").replace("type(r)", "type(rows)")
    rc, out, err = _run(tmp_path, code, {"rows": rows})
    assert rc == 0, err
    assert tc.parse_exec_output(out) == ["list", 3000, 2999]


def test_printed_output_without_the_marker_is_returned():
    out = tc.parse_exec_output("checking types\n<class 'str'>\n")
    assert "checking types" in out and "<class 'str'>" in out and "__RESULT__" in out


def test_unparseable_result_after_the_marker_is_returned_as_text():
    assert "not json at all" in tc.parse_exec_output("__RESULT__:\nnot json at all\n")


def test_a_big_result_is_described_without_its_blob():
    rows = [{"id": i, "name": f"n{i}", "v": 1.5} for i in range(5000)]
    text = tc.describe_result("var_1", rows, max_bytes=2000)
    assert "total_rows=5000" in text and "returned_rows=5000" in text
    assert "id:int" in text and "name:str" in text and "v:float" in text
    assert "var_1" in text and "n4" in text and "n4999" not in text
    assert len(text.encode()) < 4000
    assert "file_storage" not in text and ".json" not in text


def test_a_small_result_states_its_shape_and_keeps_the_data():
    text = tc.describe_result("var_2", [{"a": 1}, {"a": 2}], max_bytes=2000)
    assert "total_rows=2" in text and "a:int" in text and json.dumps([{"a": 1}, {"a": 2}]) in text


def test_a_truncated_result_says_so():
    text = tc.describe_result("var_3", [{"a": i} for i in range(10)], max_bytes=2000, more_rows_exist=True)
    assert "more rows exist" in text and "returned_rows=10" in text


@pytest.mark.parametrize("query,expected_limit,capped", [
    ('{"collection": "c"}', tc.MONGO_DEFAULT_LIMIT + 1, True),
    ('{"collection": "c", "limit": 3}', 3, False),
])
def test_mongo_queries_without_a_limit_do_not_silently_return_five(query, expected_limit, capped):
    sent, was_defaulted = tc.with_mongo_default_limit(query)
    assert json.loads(sent)["limit"] == expected_limit and was_defaulted is capped


def test_sql_text_is_not_rewritten():
    assert tc.with_mongo_default_limit("SELECT 1") == ("SELECT 1", False)
