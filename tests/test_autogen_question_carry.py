"""A scheduled or Ray turn with no coder code writes its own script from the user's words.

Owner report: "count how many rows are there", then "give me on entire dataset".
The script was written from the second message alone, so it grouped by an
arbitrary column instead of counting rows.
"""
from app.agents.execution_agent import _autogenerate_code
from app.core.question_carry import carried_question, is_scope_only

SCHEMA = {"VendorID": "int", "payment_type": "int", "fare_amount": "double"}


def _run(code, rows):
    import pandas as pd
    ns = {}
    exec(code, ns)  # noqa: S102 - the script under test, on a toy frame
    return ns["main"](pd.DataFrame(rows))


def _msgs(*pairs):
    return [{"role": r, "content": c} for r, c in pairs]


def test_followup_counts_rows_of_the_earlier_question():
    code = _autogenerate_code({"schema": SCHEMA, "messages": _msgs(
        ("user", "count how many rows are there"), ("assistant", "about"),
        ("user", "give me on entire dataset"))})
    out = _run(code, [{"VendorID": 1, "payment_type": 1, "fare_amount": 2.0}] * 7)
    assert out["row_count"].tolist() == [7]


def test_row_count_question_alone_counts_rows():
    code = _autogenerate_code({"schema": SCHEMA, "messages": _msgs(("user", "how many rows does it have"))})
    assert _run(code, [{"VendorID": 1, "payment_type": 1, "fare_amount": 1.0}] * 3)["row_count"].tolist() == [3]


def test_a_grouped_count_is_not_a_bare_row_count():
    code = _autogenerate_code({"schema": SCHEMA, "messages": _msgs(("user", "count rows by payment_type"))})
    assert "row_count" not in code


def test_carried_question_only_for_scope_only_followups():
    assert is_scope_only("give me on entire dataset")
    assert not is_scope_only("average fare by payment type on the entire dataset, grouped by month and vendor please")
    assert carried_question("give me on entire dataset", ["avg fare", "give me on entire dataset"]) == "avg fare"
    assert carried_question("give me on entire dataset", []) == "give me on entire dataset"
