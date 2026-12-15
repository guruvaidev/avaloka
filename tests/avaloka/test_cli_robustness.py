"""What the CLI does when the user gets it wrong.

Every case here was reproduced against the CLI before being fixed. Two classes
of failure showed up, and the second is the dangerous one:

* input pandas rejects -> a raw traceback, with no statement of which input was
  at fault or what to do about it;
* input pandas *accepts* -> a complete mission, a validation verdict and an
  economic multiplier computed over a header with no rows, or over binary
  content parsed as one column of mojibake.

A tool that fabricates a confident analysis of nothing is worse than one that
crashes, so the loader now refuses and the CLI reports the refusal in a
sentence.
"""
from __future__ import annotations

import bz2
import gzip
import io
import lzma
import random
import sys
import tarfile
import zipfile
import zlib

import pandas as pd
import pytest
from typer.testing import CliRunner

from avaloka.cli import app
from avaloka.io.loader import UnusableDataset, load_dataset, refuse_binary_text
from avaloka.io.sharding import peek_columns, write_shards

runner = CliRunner()


def flat(output: str) -> str:
    """CLI output with its line wrapping undone.

    Rich wraps prose to the terminal width, which is 80 columns under
    ``CliRunner`` and wider on most developer machines. That is the right
    behaviour for an error sentence -- the alternative is text running off the
    screen -- but it means a phrase can be split at any point, so an assertion
    that a sentence was printed must not depend on where the break landed.
    Paths and commands are a different matter: those must survive unwrapped,
    and are asserted against the raw output.
    """
    return " ".join(output.split())


@pytest.fixture
def good_csv(tmp_path):
    path = tmp_path / "churn.csv"
    pd.DataFrame({
        "customer_id": [f"C{i:03d}" for i in range(12)],
        "region": ["north", "south"] * 6,
        "monthly_spend": [29.0, 99.0] * 6,
        "tenure_months": list(range(1, 13)),
        "churned": [1, 0] * 6,
    }).to_csv(path, index=False)
    return path


# ── Datasets that parse but hold nothing to analyse ─────────────────────────

def test_header_with_no_rows_is_refused(tmp_path):
    path = tmp_path / "empty.csv"
    path.write_text("a,b\n")

    with pytest.raises(UnusableDataset) as excinfo:
        load_dataset(str(path))

    message = str(excinfo.value)
    assert "no rows" in message
    assert "a, b" in message, "name the headers so the user can see what was read"
    assert len(message) < 400


ROWS = b"customer,spend\n" * 200

#: gzip stamps the write time into its header, and the old loader judged the
#: text those bytes decoded to, so the answer depended on the clock. Fixed
#: stamps, one per answer it gave: refused, accepted as a table, ParserError.
MTIMES = {"was-refused": 1796000000, "was-accepted": 1796065595,
          "was-parser-error": 1796014602}


def _zipped(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("data.csv", data)
    return buffer.getvalue()


@pytest.mark.parametrize("blob", [
    *[pytest.param(gzip.compress(ROWS, mtime=m), id=f"gzip-{name}")
      for name, m in MTIMES.items()],
    pytest.param(_zipped(ROWS), id="zip"),
    pytest.param(bz2.compress(ROWS), id="bzip2"),
    pytest.param(lzma.compress(ROWS), id="xz"),
    pytest.param(zlib.compress(b"".join(b"C%d,%d\n" % (i, i * i) for i in range(2000))),
                 id="no-signature"),
    pytest.param(bytes(range(128, 256)) * 8, id="high-byte-binary"),
])
@pytest.mark.parametrize("filename", ["junk.csv", "junk.tsv", "junk.dat"])
def test_binary_content_named_csv_is_refused(tmp_path, blob, filename):
    """The realistic mistake is a compressed or renamed file with a .csv name."""
    path = tmp_path / filename
    path.write_bytes(blob)

    with pytest.raises(UnusableDataset) as excinfo:
        load_dataset(str(path))

    message = str(excinfo.value)
    assert "unreadable" in message, (
        "binary must be reported as unreadable, not as 'no rows' — the latter "
        "sends the user to their export settings instead of to the file type"
    )
    assert len(message) < 400, "an error that scrolls the terminal is not read"


@pytest.mark.parametrize("fmt, rows", [("orc", 100_000), ("parquet", 100_000), ("orc", 1)])
def test_a_columnar_file_named_csv_is_refused(tmp_path, fmt, rows):
    """At 100,000 rows an ORC file read as CSV used to load."""
    path = tmp_path / "junk.csv"
    frame = pd.DataFrame({"a": range(rows), "b": ["x"] * rows})
    getattr(frame, f"to_{fmt}")(path)

    with pytest.raises(UnusableDataset, match="unreadable"):
        load_dataset(str(path))


def test_the_streamed_shard_path_refuses_it_too(tmp_path):
    """A swarm run streams a CSV into shards without loading it whole first."""
    path = tmp_path / "junk.csv"
    path.write_bytes(gzip.compress(ROWS, mtime=MTIMES["was-accepted"]))

    assert peek_columns(path) is None
    with pytest.raises(UnusableDataset, match="gzip"):
        write_shards(path, [tmp_path / "a", tmp_path / "b"])


@pytest.mark.parametrize("filename, sep, compress", [
    # At this stamp the compressed bytes sniffed as the wrong delimiter and the
    # table came back as one column.
    pytest.param("spend.csv.gz", b",",
                 lambda d: gzip.compress(d, mtime=MTIMES["was-refused"]), id="csv.gz"),
    pytest.param("spend.tsv.gz", b"\t", lambda d: gzip.compress(d, mtime=0), id="tsv.gz"),
    pytest.param("spend.csv.bz2", b",", bz2.compress, id="csv.bz2"),
    pytest.param("spend.csv.xz", b",", lzma.compress, id="csv.xz"),
    pytest.param("spend.csv.zip", b",", _zipped, id="csv.zip"),
])
def test_a_compressed_csv_under_its_own_name_still_loads(tmp_path, filename, sep, compress):
    data = b"customer" + sep + b"spend\n" + b"".join(
        b"C%03d" % i + sep + b"%d\n" % i for i in range(200))
    path = tmp_path / filename
    path.write_bytes(compress(data))

    handle = load_dataset(str(path))

    assert list(handle.frame.columns) == ["customer", "spend"]
    assert handle.n_rows == 200


def test_binary_inside_a_compressed_name_is_refused(tmp_path):
    path = tmp_path / "twice.csv.gz"
    path.write_bytes(gzip.compress(gzip.compress(ROWS, mtime=MTIMES["was-accepted"])))

    with pytest.raises(UnusableDataset, match="unreadable"):
        load_dataset(str(path))


@pytest.mark.parametrize("filename", ["plain.csv.gz", "plain.csv.zip", "plain.csv.xz"])
def test_a_compressed_name_that_does_not_decompress_is_refused(tmp_path, filename):
    path = tmp_path / filename
    path.write_bytes(ROWS)

    with pytest.raises(UnusableDataset, match="does not decompress"):
        load_dataset(str(path))


@pytest.mark.parametrize("data", [
    pytest.param("city,spend\nZ\u00fcrich,1\nS\u00e3o Paulo,2\n".encode("latin-1"), id="latin-1"),
    pytest.param(b"city,spend\nPune,1\nOslo,2\n" + b"\x00" * 4096, id="nul-padded"),
    pytest.param(b"city,spend\r\nPune,1\r\nOslo,2\r\n\x1a", id="dos-eof-mark"),
    pytest.param(b"BZh,PAR1\n1,2\n3,4\n", id="header-resembling-a-signature"),
])
def test_text_with_unusual_bytes_is_not_mistaken_for_binary(tmp_path, data):
    path = tmp_path / "ok.csv"
    path.write_bytes(data)

    frame = load_dataset(str(path)).frame

    # NUL padding and the end-of-file mark still parse as a trailing blank row,
    # as they did; what matters here is that the file is read.
    assert len(frame) >= 2 and frame.columns.size == 2


def _tarred(data: bytes) -> bytes:
    buffer = io.BytesIO()
    with tarfile.open(fileobj=buffer, mode="w") as archive:
        member = tarfile.TarInfo("data.csv")
        member.size = len(data)
        archive.addfile(member, io.BytesIO(data))
    return buffer.getvalue()


TINY = b"id,amount\n1,2\n3,4\n5,6\n"
FILLER = b"readable text with no control bytes in it, " * 20


@pytest.mark.parametrize("blob, kind", [
    pytest.param(b"\x04\x22\x4d\x18" + FILLER, "LZ4", id="lz4-frame"),
    pytest.param(b"\xff\x06\x00\x00sNaPpY" + FILLER, "snappy", id="framed-snappy"),
    pytest.param(b"\x50\x2a\x4d\x18\x04\x00\x00\x00abcd" + FILLER, "zstd", id="zstd-skippable"),
    pytest.param(_tarred(TINY), "tar archive", id="tar"),
    pytest.param(b"Rar!\x1a\x07\x01\x00" + FILLER, "RAR", id="rar"),
    pytest.param(b"ARROW1\x00\x00" + FILLER, "Arrow", id="arrow"),
    pytest.param(b"SQLite format 3\x00" + FILLER, "SQLite", id="sqlite"),
    pytest.param(b"GIF89a\x64\x00\x64\x00\xf7\x00\x00" + FILLER, "GIF", id="gif"),
    pytest.param(b"\xff\xd8\xff\xe0" + FILLER, "JPEG", id="jpeg"),
    pytest.param(zlib.compress(TINY), "zlib", id="zlib-tiny-9c"),
    pytest.param(zlib.compress(TINY, 9), "zlib", id="zlib-tiny-da"),
    pytest.param(b"\xef\xbb\xbf" + gzip.compress(ROWS, mtime=0), "gzip", id="utf8-bom-then-gzip"),
    pytest.param(b"\xff\xfe" + gzip.compress(ROWS, mtime=0), "gzip", id="utf16-bom-then-gzip"),
    pytest.param(b"\xff\xfe" + b"".join(i.to_bytes(2, "little") for i in range(0xD700, 0xE100, 7)),
                 "binary data", id="utf16-bom-then-binary"),
    pytest.param(b"\x00\x00\xfe\xff" + "a,b\n1,2\n".encode("utf-32-be"), "UTF-32 text", id="utf32-be-bom"),
    pytest.param("a,b\n1,2\n".encode("utf-32"), "UTF-32 text", id="utf32-le-bom"),
    pytest.param("city,spend\nPune,1\n".encode("utf-16-le"), "without a byte-order mark", id="utf16-le"),
    pytest.param("city,spend\nPune,1\n".encode("utf-16-be"), "without a byte-order mark", id="utf16-be"),
])
def test_the_refusal_names_what_it_found(tmp_path, blob, kind):
    path = tmp_path / "junk.csv"
    path.write_bytes(blob)

    with pytest.raises(UnusableDataset) as excinfo:
        refuse_binary_text(path)

    assert kind in str(excinfo.value).split("it holds ")[1].split(". ")[0]


@pytest.mark.parametrize("data", [
    pytest.param(b"GIF89a_id,score\n1,2\n", id="gif-like"),
    pytest.param(b"x^2,y\n1,2\n", id="zlib-like-5e"),
    pytest.param("xœ,y\n1,2\n".encode("cp1252"), id="zlib-like-9c"),
    pytest.param("xÚ,y\n1,2\n".encode("latin-1"), id="zlib-like-da"),
    pytest.param("xگ,y\n1,2\n".encode("utf-8"), id="zlib-like-utf8"),
    pytest.param(b"a" * 257 + b"ustar,b\n1,2\n", id="tar-like"),
    pytest.param(b"Rar!,SQLite format 3,ARROW1,ORC\n1,2,3,4\n", id="other-words"),
    pytest.param(b"%PDF-1.x_flag,name\n1,a\n", id="pdf-like"),
    pytest.param(b"ORC_ID,code\n1,ORC1\n2,ORC7", id="orc-like"),
    pytest.param(b"PAR1,score\n1,2\n3,PAR1", id="parquet-like"),
    pytest.param("a,b\n1,2\n".encode("utf-16"), id="utf16-with-bom"),
    # A replacement character someone's export wrote is text, not a decode error.
    pytest.param(("id,t\n" + "1,caf\ufffd\n" * 40).encode("utf-16"), id="utf16-with-u-fffd"),
    pytest.param(("id,t\n" + "1,\U0001F600\n" * 40).encode("utf-16"), id="utf16-surrogate-pairs"),
])
def test_text_resembling_a_signature_passes_the_check(tmp_path, data):
    path = tmp_path / "ok.csv"
    path.write_bytes(data)

    refuse_binary_text(path)


@pytest.mark.parametrize("data, columns", [
    pytest.param(b"a,b\n1,2\n3,4\n" + b"\x00" * 8192 + b"\n", 2, id="nul-padding-then-newline"),
    pytest.param(b"a,b\n1,2\n3,4\n" + b"\x00" * 4096 + b"\x1a", 2, id="nul-padding-then-eof-mark"),
    pytest.param(b"id,name\n" + b"".join(b"%d,bob\x00\x00\x00\x00\x00\n" % i for i in range(100)),
                 2, id="nul-padded-cells"),
    pytest.param(b"id,a,b\n" + b"".join(b"%d,\x00,5\n" % i for i in range(100)),
                 2, id="nul-null-marker"),
    pytest.param(b"code,name\n" + b"".join(b"%d,ab" % i + b"\x00" * 14 + b"\n" for i in range(200)),
                 2, id="nul-fixed-width"),
    pytest.param(b"id,t\n" + b"".join(b"%d,N\x08NA\x08AM\x08ME\x08E\n" % i for i in range(100)),
                 2, id="backspace-overstrike"),
    pytest.param(b"id,tags\n" + b"".join(b"%d,a\x1fb\x1fc\x1fd\n" % i for i in range(200)),
                 2, id="unit-separators-in-a-cell"),
])
def test_text_with_control_bytes_that_loaded_before_still_loads(tmp_path, data, columns):
    path = tmp_path / "ok.csv"
    path.write_bytes(data)

    assert load_dataset(str(path)).frame.columns.size == columns


def test_iso_2022_text_is_not_mistaken_for_binary(tmp_path):
    path = tmp_path / "ok.csv"
    text = "city,spend\n" + "\uc11c\uc6b8 \ubd80\uc0b0,1\n" * 40
    path.write_bytes(text.encode("iso2022_kr"))

    refuse_binary_text(path)


def test_random_bytes_behind_a_utf16_mark_are_refused(tmp_path):
    path = tmp_path / "junk.csv"
    path.write_bytes(b"\xff\xfe" + random.Random(1).randbytes(5000))

    with pytest.raises(UnusableDataset, match="binary data"):
        refuse_binary_text(path)


def test_a_tsv_is_called_a_tsv(tmp_path):
    path = tmp_path / "junk.tsv"
    path.write_bytes(gzip.compress(ROWS, mtime=0))

    with pytest.raises(UnusableDataset) as excinfo:
        load_dataset(str(path))

    assert "as TSV text" in str(excinfo.value) and "CSV" not in str(excinfo.value)


def test_an_archive_of_several_files_says_so(tmp_path):
    path = tmp_path / "two.csv.zip"
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr("a.csv", ROWS)
        archive.writestr("b.csv", ROWS)

    with pytest.raises(UnusableDataset, match="more than one file"):
        load_dataset(str(path))


def test_zst_without_its_package_says_what_to_install(tmp_path, monkeypatch):
    monkeypatch.setitem(sys.modules, "zstandard", None)
    path = tmp_path / "a.csv.zst"
    path.write_bytes(b"\x28\xb5\x2f\xfd" + FILLER)

    with pytest.raises(UnusableDataset, match="zstandard"):
        load_dataset(str(path))


def test_a_real_single_column_csv_is_not_mistaken_for_binary(tmp_path):
    """The binary check tests column *names*, not column count.

    A one-column CSV is perfectly ordinary and must still load.
    """
    path = tmp_path / "one.csv"
    path.write_text("customer_id\nC001\nC002\n")

    handle = load_dataset(str(path))

    assert handle.n_rows == 2
    assert list(handle.frame.columns) == ["customer_id"]


def test_a_good_dataset_still_loads(good_csv):
    handle = load_dataset(str(good_csv))
    assert handle.n_rows == 12
    assert handle.n_cols == 5


# ── Mistakes in the arguments ───────────────────────────────────────────────

def test_unknown_target_column_suggests_the_right_one(good_csv, tmp_path):
    """A typo used to surface as pandas' KeyError several agents deep."""
    result = runner.invoke(app, ["train", str(good_csv), "--target", "churnd",
                                 "-o", str(tmp_path / "out")])

    assert result.exit_code == 1
    assert "no column named 'churnd'" in flat(result.output)
    assert "churned" in result.output, "must suggest the near-miss"
    assert "Traceback" not in result.output


def test_unknown_metric_is_rejected_before_any_work(good_csv, tmp_path):
    """An unknown metric produced a None score, which then crashed formatting.

    The crash surfaced in the persona's closing line, a long way from the
    argument that caused it.
    """
    result = runner.invoke(app, ["train", str(good_csv), "--target", "churned",
                                 "--metric", "rocauc", "-o", str(tmp_path / "out")])

    assert result.exit_code == 1
    assert "roc_auc" in result.output, "must suggest the correct spelling"
    assert "Traceback" not in result.output


def test_missing_file_says_what_is_accepted(tmp_path):
    result = runner.invoke(app, ["analyze", str(tmp_path / "nope.csv"), "--goal", "x",
                                 "-o", str(tmp_path / "out")])

    assert result.exit_code == 1
    assert "can't reach that dataset" in flat(result.output)


def test_a_directory_is_not_a_dataset(tmp_path):
    result = runner.invoke(app, ["analyze", str(tmp_path), "--goal", "x",
                                 "-o", str(tmp_path / "out")])

    assert result.exit_code == 1
    assert "directory, not a dataset" in flat(result.output)


def test_unwritable_output_fails_before_the_work(good_csv, tmp_path):
    """Checked up front: discovering it after the mission wastes the whole run."""
    blocker = tmp_path / "blocked"
    blocker.write_text("I am a file, not a directory")

    result = runner.invoke(app, ["analyze", str(good_csv), "--goal", "x",
                                 "-o", str(blocker / "out")])

    assert result.exit_code == 1
    assert "can't write results" in flat(result.output)


# ── A successful run has to actually say something ──────────────────────────

def test_a_successful_analysis_reports_its_findings(good_csv, tmp_path):
    """The bundle always held the findings; the console did not.

    A run that prints an economic multiplier and a bare verdict, with no
    statement of what was found, has answered a question nobody asked.
    """
    out = tmp_path / "out"
    result = runner.invoke(app, ["analyze", str(good_csv), "--goal",
                                 "who is at risk of churning?", "-o", str(out), "--quiet"])

    assert result.exit_code == 0, result.output
    assert "What I found" in result.output
    assert "Deliverables" in result.output
    assert "executive_report.html" in result.output, "point at what to open next"


def test_a_warn_verdict_says_which_check_warned(good_csv, tmp_path):
    """"WARN" on its own is not actionable; the failing check has the reason."""
    out = tmp_path / "out"
    result = runner.invoke(app, ["analyze", str(good_csv), "--goal", "x",
                                 "-o", str(out), "--quiet"])

    assert "Validation verdict" in result.output
    verdict = (result.output.split("Validation verdict")[1]).splitlines()
    if "WARN" in verdict[0] or "FAIL" in verdict[0]:
        assert any(":" in line for line in verdict[1:4]), (
            "a non-passing verdict must name the check that produced it"
        )


# ── Help is the first thing a new user reads ────────────────────────────────

def test_help_leads_with_a_runnable_example():
    result = runner.invoke(app, ["--help"])
    assert result.exit_code == 0
    assert "avaloka analyze" in result.output
    assert "Release 1" not in result.output, "internal release numbering is not user-facing"


def test_version_flag_exists():
    """`avaloka version` existed; `--version` is where people look."""
    result = runner.invoke(app, ["--version"])
    assert result.exit_code == 0
    assert result.output.strip()
