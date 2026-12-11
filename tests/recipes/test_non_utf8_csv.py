"""A CSV that is not UTF-8 (Excel on Windows, the shipped football sample) is analysed, not a 500."""
from pathlib import Path

import pytest

import avaloka.recipes.library as lib
from avaloka.recipes import Intent, Verdict
from avaloka.recipes.ask import answer
from avaloka.recipes.engine import readable
from avaloka.recipes.run import load_and_run

REPO = Path(__file__).resolve().parents[2]
TEXT = "team;city;wins\n" + "".join(f"Bayern München {i % 3};Köln;{(i * 7) % 11 + 1.5}\n" for i in range(90))
INTENT = Intent("which team wins most", "segment", {"measure": "wins", "dimension": "team"}, 1.0, "fixture")


@pytest.mark.parametrize("encoding", ["cp1252", "utf-16", "utf-8", "utf-8-sig"])
def test_a_csv_in_a_windows_encoding_is_analysed(tmp_path, encoding):
    p = tmp_path / "wins.csv"
    p.write_bytes(TEXT.encode(encoding))
    result = load_and_run(lib.SEGMENT, INTENT, p)
    assert result.verdict in (Verdict.PASS, Verdict.QUALIFIED), (result.verdict, result.reason)
    assert "München" in str(result.report["charts"])
    assert result.notebook is not None


def test_the_copy_is_removed_and_the_original_untouched(tmp_path):
    p = tmp_path / "wins.csv"
    p.write_bytes(TEXT.encode("cp1252"))
    with readable(p) as data:
        assert Path(data) != p and Path(data).read_text(encoding="utf-8") == TEXT
    assert not Path(data).exists() and p.read_bytes() == TEXT.encode("cp1252")


def test_the_shipped_football_sample_answers():
    result, _ = answer(REPO / "app/sample_data/2021-2022 Football Team Stats.csv", "which country has the most wins?",
                       clarify={"parameter": "measure", "option": "W"})
    assert result.verdict in (Verdict.PASS, Verdict.QUALIFIED), (result.verdict, result.reason, result.refusal)


def test_nan_written_in_a_csv_is_a_missing_value(tmp_path):
    p = tmp_path / "m.csv"
    p.write_text("a,b,c\n" + "".join(f"{i},{i * 2 + i % 3},{'nan' if i % 7 == 0 else i % 5}\n" for i in range(90)))
    result, _ = answer(p, "Which columns move together?")
    assert result.verdict in (Verdict.PASS, Verdict.QUALIFIED), (result.verdict, result.reason)


def test_the_shipped_youtube_sample_answers():
    f = next((REPO / "app/sample_data").glob("Global*YouTube*.csv"))
    result, _ = answer(f, "Which columns move together?")
    assert result.verdict in (Verdict.PASS, Verdict.QUALIFIED), (result.verdict, result.reason)
