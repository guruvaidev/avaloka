"""A Ray artifact keeps 1,000 rows; the reply has to say when the result had more."""
from app.agents import execution_agent as ea


def test_a_cut_result_says_how_many_rows_there_were():
    note = ea.artifact_cut_note({"output_rows": [{}] * 1000, "output_row_count": 25_000})
    assert "1,000" in note and "25,000" in note and "download" in note


def test_a_whole_result_says_nothing():
    assert ea.artifact_cut_note({"output_rows": [{}] * 5, "output_row_count": 5}) == ""
    assert ea.artifact_cut_note({"output_rows": []}) == ""
    assert ea.artifact_cut_note({}) == ""
