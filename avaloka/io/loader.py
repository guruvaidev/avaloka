"""Dataset ingestion for the narrow initial market: tabular files.

Reads the formats the product declares it accepts: CSV, TSV, JSON, XML,
Parquet, ORC, Avro and Excel. Database and object-storage connectors slot in
behind the same :class:`DatasetHandle`.

Four of those had no branch here at all, and the two failure shapes they
produced were not equally visible. JSON and ORC raised; **XML and Avro were
accepted by the delimiter sniffer** and came back as a one-column frame named
after the file's own declaration or its binary schema header. A frame like
that profiles, narrates and prices exactly like a real table, so the gap was
invisible from the outside -- which is why loading is defensive here but never
silent: a file that cannot be read correctly raises
:class:`UnusableDataset` naming what was wrong with it.

Only Avro needs a library outside this package's declared dependencies;
pandas and pyarrow cover the rest, and XML uses the standard library's
``etree`` parser when ``lxml`` is absent.
"""

from __future__ import annotations

import codecs
import hashlib
import re
import zlib
from dataclasses import dataclass, field
from typing import Any
from pathlib import Path

import pandas as pd

from avaloka.stats import _looks_like_dates


class UnusableDataset(ValueError):
    """The file was read, but what came back cannot be analysed.

    Distinct from a parse failure. The dangerous case is not the file pandas
    refuses — that surfaces loudly — it is the file pandas *accepts* and turns
    into a plausible-looking frame: a header with no rows, or binary content
    read as one wide column of mojibake. Both previously produced a complete
    mission, a validation verdict and an economic multiplier computed over
    nothing at all.
    """


@dataclass
class DatasetHandle:
    """A loaded dataset plus the provenance needed for lineage."""

    frame: pd.DataFrame
    source: str
    fmt: str
    sha256: str
    n_rows: int
    n_cols: int
    delimiter: str | None = None
    # The read that produced ``frame``, as arguments someone else could repeat:
    # the generated analysis.py is written from this, so the script a user is
    # handed reads the file the way the analysis did. ``kind`` is "csv",
    # "parquet" or "excel"; a CSV also carries sep, encoding, encoding_errors,
    # keep_default_na and na_values (None when pandas' defaults were used).
    read: dict[str, Any] = field(default_factory=dict)


def _name_preview(names: list[str], limit: int = 6, width: int = 24) -> str:
    """A short, bounded rendering of column names for an error message.

    A malformed file can parse into one column whose name is the entire first
    line, so this is truncated on both axes: an error that scrolls the terminal
    is not an error anyone reads.
    """
    shown = [n if len(n) <= width else n[: width - 1] + "\u2026" for n in names[:limit]]
    return ", ".join(shown) + ("\u2026" if len(names) > limit else "")


def _printable_ratio(text: str) -> float:
    """Share of characters that could plausibly appear in a column name."""
    if not text:
        return 0.0
    ok = sum(1 for ch in text if ch.isprintable() and (ch.isalnum() or ch in " _-.:/()[]#%&+"))
    return ok / len(text)


def _reject_unusable(frame: pd.DataFrame, path: Path, fmt: str) -> None:
    """Refuse a frame that parsed but holds no analysable data.

    Every message names the file and says what to do, because this fires on
    someone's first run more often than on their hundredth.
    """
    names = [str(c) for c in frame.columns]

    # "Is this even text?" comes first. A binary file usually parses to a
    # single wide mojibake header and zero rows, so checking rows first
    # reported "no rows" and sent the user looking at their export settings
    # instead of at the fact that they passed a .xlsx or a .gz.
    unreadable = [n for n in names if _printable_ratio(n) < 0.7]
    if names and len(unreadable) > len(names) / 2:
        raise UnusableDataset(
            f"{path.name} does not look like {fmt.upper()} text — its column "
            "names are unreadable, which usually means the file is binary, "
            "compressed, or in an encoding I could not detect. Re-export it as "
            "UTF-8 CSV, or pass a Parquet or Excel file."
        )

    if frame.shape[1] == 0:
        raise UnusableDataset(
            f"{path.name} has no usable columns. If this is a spreadsheet, check "
            "the header is not sitting below a title block."
        )

    if frame.shape[0] == 0:
        raise UnusableDataset(
            f"{path.name} has column headers but no rows ({_name_preview(names)}). "
            "There is nothing to analyse. Check the export actually wrote its rows."
        )


#: Leading bytes of the containers most often handed over under a text name.
#: Each holds a byte or a shape that a text export does not begin with.
_BINARY_SIGNATURES = (
    (b"\x1f\x8b\x08", "gzip-compressed data"),
    (b"PK\x03\x04", "a zip archive (an .xlsx workbook is one)"),
    (b"PK\x05\x06", "an empty zip archive"),
    (b"\xfd7zXZ\x00", "xz-compressed data"),
    (b"\x28\xb5\x2f\xfd", "zstd-compressed data"),
    (b"\x04\x22\x4d\x18", "LZ4-compressed data"),
    (b"\xff\x06\x00\x00sNaPpY", "snappy-compressed data"),
    (b"7z\xbc\xaf\x27\x1c", "a 7-Zip archive"),
    (b"Rar!\x1a\x07", "a RAR archive"),
    (b"\xd0\xcf\x11\xe0\xa1\xb1\x1a\xe1", "a legacy Office file (.xls or .doc)"),
    (b"Obj\x01", "an Avro container"),
    (b"ARROW1\x00\x00", "an Arrow (Feather) file"),
    (b"SQLite format 3\x00", "a SQLite database"),
    (b"\x89PNG\r\n\x1a\n", "a PNG image"),
)
#: Signatures that need more than a fixed prefix, because the prefix alone is
#: printable and could open a header row.
_BINARY_PATTERNS = (
    # bzip2: the block (or end-of-stream) marker after the level digit.
    (re.compile(rb"BZh[1-9](?:1AY&SY|\x17rE8P\x90)"), "bzip2-compressed data"),
    (re.compile(rb"[\x50-\x5f]\x2a\x4d\x18"), "zstd-compressed data"),
    # GIF: a NUL or control byte in the screen descriptor.
    (re.compile(rb"GIF8[79]a.{0,6}?[\x00-\x08\x0e-\x1f]", re.DOTALL), "a GIF image"),
    (re.compile(rb"\xff\xd8\xff[\xc0-\xfe]"), "a JPEG image"),
    (re.compile(rb"%PDF-[12]\.[0-9][\r\n%]"), "a PDF document"),
    # tar: the magic sits after the first member's name and sizes.
    (re.compile(rb".{257}ustar(?:\x00|  \x00)", re.DOTALL), "a tar archive"),
)
_ZLIB_HEADERS = (b"x\x01", b"x\x5e", b"x\x9c", b"x\xda")
#: Control bytes counted as evidence of binary. Left out: NUL (judged by its
#: pattern), backspace (overstrike), tab, line breaks, vertical tab, form
#: feed, the DOS end-of-file mark, escape, and the 0x1C-0x1F field separators.
_CONTROL_BYTES = bytes([*range(1, 8), *range(14, 26)])
#: Never evidence on their own. Both groups together are: binary spreads over
#: all control bytes, where text with a control-byte delimiter uses one group.
_SEPARATOR_BYTES = bytes([8, *range(28, 32)])
_BINARY_SAMPLE_BYTES = 64 * 1024
_FOOTER_BYTES = 8


def _pandas_compression(path: Path) -> str | None:
    """The decompression ``pd.read_csv`` applies to this name (``x.csv.gz``)."""
    from pandas.io.common import infer_compression

    return infer_compression(str(path), "infer")


def _is_zlib(head: bytes) -> bool:
    """A zlib header that really inflates: ``x`` plus a high byte can be text."""
    if not head.startswith(_ZLIB_HEADERS):
        return False
    stream = zlib.decompressobj()
    try:
        stream.decompress(head, _BINARY_SAMPLE_BYTES)
    except zlib.error:
        return False
    return bool(stream.eof or stream.unconsumed_tail or len(head) >= _BINARY_SAMPLE_BYTES)


def _signature_kind(head: bytes) -> str | None:
    for signature, kind in _BINARY_SIGNATURES:
        if head.startswith(signature):
            return kind
    for pattern, kind in _BINARY_PATTERNS:
        if pattern.match(head):
            return kind
    return "zlib-compressed data" if _is_zlib(head) else None


def _footer_kind(head: bytes, tail: bytes, size: int) -> str | None:
    """Parquet and ORC, whose leading magic is printable: judged with the end
    of the file too. A large ORC file can be mostly readable bytes."""
    if head.startswith(b"PAR1") and tail.endswith(b"PAR1") and size >= 12:
        footer = int.from_bytes(tail[-8:-4], "little")
        if 0 < footer <= size - 12:
            return "a Parquet file"
    # The ORC postscript closes with its own magic field, then its length.
    if head.startswith(b"ORC") and tail[-8:-1] == b"\x82\xf4\x03\x03ORC":
        return "an ORC file"
    return None


def _nul_alternates(body: bytes) -> bool:
    """NULs on one side of every byte pair, as UTF-16 and UTF-32 write ASCII.
    NUL padding and NUL null-markers fall on both sides about equally."""
    shares = [half.count(0) / len(half) for half in (body[0::2], body[1::2]) if half]
    return len(shares) == 2 and max(shares) > 0.8 and min(shares) < 0.6


def _binary_kind(head: bytes) -> str | None:
    """What ``head`` is, when it is not delimited text; ``None`` when it may be."""
    if head.startswith((b"\x00\x00\xfe\xff", b"\xff\xfe\x00\x00")):
        return "UTF-32 text"
    if head.startswith((b"\xff\xfe", b"\xfe\xff")):
        # UTF-16 by its byte-order mark, if what follows decodes as such.
        codec = "utf-16-le" if head.startswith(b"\xff\xfe") else "utf-16-be"
        kind = _signature_kind(head[2:])
        if kind:
            return kind
        # Unpaired surrogates mark what is not UTF-16. They are passed through
        # to be counted, so a U+FFFD the file really holds is not one.
        text = codecs.getincrementaldecoder(codec)("surrogatepass").decode(head[2:], False)
        bad = sum(0xD800 <= ord(ch) <= 0xDFFF or (ord(ch) < 32 and ord(ch) in _CONTROL_BYTES)
                  for ch in text)
        return "binary data" if bad >= 4 and bad > len(text) * 0.01 else None
    head = head.removeprefix(codecs.BOM_UTF8)
    kind = _signature_kind(head)
    if kind:
        return kind
    # Padding after the last row, in any mix, is harmless.
    body = head.rstrip(b"\x00\r\n\x1a")
    if b"\x1b$)" in body:  # ISO-2022 text switches sets with shift out / in
        body = body.translate(None, b"\x0e\x0f")
    controls = len(body) - len(body.translate(None, _CONTROL_BYTES))
    nuls = body.count(0)
    separators = len(body) - len(body.translate(None, _SEPARATOR_BYTES))
    if controls >= 4 and (
        (controls > len(body) * 0.01 and controls + nuls > len(body) * 0.05)
        or min(controls, separators) > len(body) * 0.03
    ):
        return "binary data"
    if nuls >= 4 and _nul_alternates(body):
        return "UTF-16 or UTF-32 text without a byte-order mark"
    return None


def refuse_binary_bytes(head: bytes, name: str, fmt: str = "csv", *,
                        tail: bytes = b"", size: int = 0) -> None:
    """:func:`refuse_binary_text` for a caller holding the bytes: ``head`` is
    the first 64 KiB; ``tail`` (last 8 bytes) and ``size`` let Parquet and ORC
    be recognised."""
    kind = _footer_kind(head, tail, size) or _binary_kind(head)
    if kind is not None:
        raise UnusableDataset(
            f"{name} is unreadable as {fmt.upper()} text: it holds {kind}. "
            f"Decompress it or re-export it as UTF-8 {fmt.upper()}; a spreadsheet "
            "or Parquet file needs its own extension."
        )


def refuse_binary_text(path: Path, fmt: str | None = None, name: str | None = None) -> None:
    """Refuse content recognised as compressed or binary before it is parsed.

    Judged on the bytes, because latin-1 decodes anything: what a gzip stream
    parsed into depended on the timestamp in its header -- usually mojibake
    column names, sometimes a tokenizer error, sometimes an accepted table.

    This is a heuristic, not a proof that a file is text: it looks at container
    signatures and the share of control bytes in the first 64 KiB, and at the
    last bytes for Parquet and ORC. Binary data further in, or a format with no
    signature and few control bytes, passes.

    A name pandas decompresses (``.csv.gz``) is judged on what it
    decompresses to. ``name`` is what the message calls the file, for a caller
    holding it under a temporary one.
    """
    from pandas.io.common import get_handle

    name = name or path.name
    if fmt is None:
        fmt = "tsv" if ".tsv" in (suffix.lower() for suffix in path.suffixes) else "csv"
    compression = _pandas_compression(path)
    try:
        with get_handle(path, "rb", compression=compression, is_text=False) as handles:
            head = handles.handle.read(_BINARY_SAMPLE_BYTES)
    except (FileNotFoundError, PermissionError, IsADirectoryError):
        raise
    except ImportError as exc:  # .zst without the zstandard package
        raise UnusableDataset(f"{name} cannot be decompressed here. {str(exc)[:200]}") from exc
    except Exception as exc:
        if not compression:
            raise
        if "Multiple files found" in str(exc):
            reason = "the archive holds more than one file; a compressed CSV must hold exactly one"
        else:
            reason = (f"its name says {compression} but it does not decompress "
                      f"({type(exc).__name__})")
        raise UnusableDataset(f"{name} is unreadable: {reason}.") from exc
    if not compression:
        size = path.stat().st_size
        with path.open("rb") as fh:
            fh.seek(max(0, size - _FOOTER_BYTES))
            tail = fh.read(_FOOTER_BYTES)
    elif len(head) < _BINARY_SAMPLE_BYTES:  # the whole content is in hand
        size, tail = len(head), head[-_FOOTER_BYTES:]
    else:
        size, tail = 0, b""
    refuse_binary_bytes(head, name, fmt, tail=tail, size=size)


def _sha256(path: Path, limit: int = 64 * 1024 * 1024) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        read = 0
        while read < limit:
            chunk = fh.read(1 << 20)
            if not chunk:
                break
            h.update(chunk)
            read += len(chunk)
    return h.hexdigest()


def _read_excel(path):
    """Read a spreadsheet, finding the header row rather than assuming row 1.

    Hand-maintained sheets routinely open with a title and a subtitle before the
    real header -- the R1 programme plan this was written against has its header
    on row 4. Reading row 1 as the header yields one named column and a frame of
    mostly-NaN, which then gets profiled as if the data were that shape.

    Picks the sheet with the most **non-empty cells** -- not the most rows; the
    docstring said rows for a while and the two are not the same ranking. The
    upload path (``file_handler/excel_connector.py::_resolve_sheet``) does rank
    by rows, so on a workbook where the longer sheet is the sparser one the two
    readers resolve *different sheets* from the same file. Anyone reading the
    old wording would have concluded they agree.

    Then takes the first row where a majority of cells are non-empty strings and
    the values below are populated.

    Neither heuristic asks what the question was about, which is a known
    limitation rather than a subtlety: see ``GroundTruth.sheet_name`` and
    ``comprehension.score_sheet``, which grade the choice, and
    ``docs/design/understanding-agent.md``.
    """
    import pandas as pd

    book = pd.read_excel(path, sheet_name=None, header=None)
    if not book:
        raise ValueError("the workbook contains no sheets")
    name, raw = max(book.items(), key=lambda kv: kv[1].notna().sum().sum())

    header_row = 0
    for i in range(min(len(raw), 20)):
        row = raw.iloc[i]
        labelled = sum(isinstance(v, str) and v.strip() != "" for v in row)
        if labelled < 2 or labelled < (row.notna().sum() or 0) * 0.6:
            continue
        below = raw.iloc[i + 1: i + 4]
        if not below.empty and below.notna().sum().sum() >= labelled:
            header_row = i
            break

    # The null-word rule below applies here as it does to a CSV: read_excel
    # turns "None" and "NA" into missing values in every column by default, so
    # a region literally called None left every group-by. A default read finds
    # the text columns, and only when there are some is the sheet read again.
    frame = pd.read_excel(path, sheet_name=name, header=header_row)
    text = _csv_text_columns(frame)
    missing = None
    if text:
        every_word = sorted(NULL_WORDS | {""})
        missing = {column: ([""] if column in text else every_word) for column in frame.columns}
        frame = pd.read_excel(path, sheet_name=name, header=header_row,
                              keep_default_na=False, na_values=missing)
    frame.attrs["na_values"] = missing
    frame.attrs["sheet_name"] = name
    frame.attrs["header_row"] = header_row + 1        # 1-based, as a human counts
    return frame


# --------------------------------------------------------------------------
# Nested documents: one stated rule, not an improvisation
# --------------------------------------------------------------------------
# JSON and XML are trees; a dataframe is a rectangle. Flattening a tree always
# throws information away, and the only dishonest option is to pick an
# interpretation silently -- which is the defect class this module keeps being
# fixed for. XML was being read as a one-column CSV named after its own
# declaration, and nothing downstream could tell.
#
# So the rule is declared here and the benchmark grades it:
#
# 1. An array of flat objects is a table: one column per key.
# 2. **Scalar nesting flattens**, joined with ``.``. ``{"a": {"b": 1}}`` gives a
#    column ``a.b``. Lossless and order-preserving, so the names a user sees are
#    derivable from the document.
# 3. **A repeated group is refused, not guessed.** A record holding an array of
#    objects is one-to-many: exploding it multiplies the row count, keeping the
#    first element drops data, and joining it to a string makes a number
#    unusable. All three are wrong in a way nothing downstream can detect, so
#    the reader refuses and names the offending key.
# 4. **More than one candidate table is refused**, naming the candidates. A
#    document with two top-level arrays has no single answer to "which table is
#    this", and choosing the longer one is a coin toss presented as a fact.
#
# Refusing is the point. A loud refusal naming the key costs the user one
# decision; a silent guess costs them a wrong answer they cannot see.
NESTED_SEPARATOR = "."


def _repeated_groups(records: list[dict]) -> list[str]:
    """Keys whose value is a list of objects -- a one-to-many, in any record."""
    offenders: list[str] = []
    for record in records:
        if not isinstance(record, dict):
            continue
        for key, value in record.items():
            if (isinstance(value, list) and value
                    and any(isinstance(item, (dict, list)) for item in value)
                    and key not in offenders):
                offenders.append(str(key))
    return offenders


def _read_json(path: Path) -> pd.DataFrame:
    """Read a JSON document under the nesting rule above.

    ``load_dataset`` had no JSON branch at all, so a ``.json`` file fell through
    to the delimiter sniffer, was read as one wide CSV row, and then failed
    ``_reject_unusable`` with "has column headers but no rows" -- an error about
    the wrong thing entirely.
    """
    import json

    try:
        document = json.loads(path.read_text(encoding="utf-8", errors="replace"))
    except json.JSONDecodeError as exc:
        raise UnusableDataset(
            f"{path.name} is not valid JSON: {exc}. Expected either an array of "
            "objects, or an object containing exactly one such array."
        ) from exc

    if isinstance(document, dict):
        # One table, or a wrapper around one. Anything else is ambiguous.
        tables = {key: value for key, value in document.items()
                  if isinstance(value, list) and value
                  and all(isinstance(item, dict) for item in value)}
        if len(tables) > 1:
            raise UnusableDataset(
                f"{path.name} holds {len(tables)} candidate tables "
                f"({sorted(tables)}). Avaloka will not choose between them: "
                "extract the one you mean, or say which key holds it.")
        if len(tables) == 1:
            records = next(iter(tables.values()))
        elif any(isinstance(v, (dict, list)) for v in document.values()):
            records = [document]          # a single nested record: one row
        else:
            records = [document]          # a flat object: one row
    elif isinstance(document, list):
        if not document:
            raise UnusableDataset(f"{path.name} contains an empty array.")
        if not all(isinstance(item, dict) for item in document):
            raise UnusableDataset(
                f"{path.name} is an array of values, not of objects, so it has "
                "no columns to name. Expected an array of objects.")
        records = document
    else:
        raise UnusableDataset(
            f"{path.name} holds a single {type(document).__name__}, which is not "
            "a table.")

    offenders = _repeated_groups(records)
    if offenders:
        raise UnusableDataset(
            f"{path.name} has repeated group(s) {offenders}: each record holds a "
            "list of objects, which is a second table rather than a column. "
            "Avaloka refuses rather than guessing -- flattening it would "
            "multiply the row count, and keeping the first element would drop "
            "data, and neither is visible in the result. Extract the nested "
            "records into their own file.")

    return pd.json_normalize(records, sep=NESTED_SEPARATOR)


def _read_xml(path: Path) -> pd.DataFrame:
    """Read an XML document under the same nesting rule.

    This is the branch whose absence was worst. There was no ``.xml`` case, so
    the suffix fell through to the delimiter sniffer, which *accepted* the file
    and returned a frame of 1,682 rows with a single column named
    ``<?xml version='1.0' encoding='utf-8'?>``. It raised nothing. The profile,
    the narration and the economics were all computed over the file's own
    declaration.

    ``lxml`` is preferred when present (it is in the ``benchmark`` extra and the
    app's dependencies) but is **not** required: pandas' ``etree`` parser is in
    the standard library, so this costs the CLI no dependency.
    """
    from xml.etree import ElementTree

    # A data file has no legitimate use for a DTD, and two attacks ride in on
    # one. Uploaded XML is untrusted input:
    #
    #   * an external entity (`<!ENTITY x SYSTEM "file:///etc/passwd">`) turns a
    #     table read into a local-file read, or an outbound request;
    #   * nested internal entities expand quadratically -- a four-level fixture
    #     measured here grew one cell to 10,000 characters, and the shape scales
    #     to memory exhaustion.
    #
    # Refusing the DOCTYPE outright stops both, and does not depend on which
    # parser runs. That matters: the structural scan below uses the standard
    # library, which happens to reject undefined external entities, while
    # `pd.read_xml` prefers `lxml`, which resolves them. So the safety of this
    # function would otherwise rest on the *order* of two unrelated steps --
    # exactly the kind of accident that survives until someone tidies it.
    head = path.read_bytes()[:4096].lstrip()
    if b"<!DOCTYPE" in head.upper():
        raise UnusableDataset(
            f"{path.name} carries a DOCTYPE / DTD declaration, which Avaloka "
            "refuses in a data file. A DTD is how an XML upload reads local "
            "files or expands into an out-of-memory error, and a table needs "
            "none. Strip the DOCTYPE and the <!ENTITY> declarations.")

    try:
        root = ElementTree.parse(path).getroot()
    except ElementTree.ParseError as exc:
        raise UnusableDataset(
            f"{path.name} is not well-formed XML: {exc}") from exc

    rows = list(root)
    if not rows:
        raise UnusableDataset(
            f"{path.name} has no child elements under <{root.tag}>, so there "
            "are no rows to read.")

    # A record whose children repeat a tag is a one-to-many, exactly as a JSON
    # array of objects is. pandas' read_xml would silently keep one and drop
    # the rest.
    offenders: list[str] = []
    for row in rows:
        seen: set[str] = set()
        for child in row:
            if child.tag in seen and child.tag not in offenders:
                offenders.append(str(child.tag))
            seen.add(child.tag)
        if any(len(grandchild) for grandchild in row):
            nested = [str(g.tag) for g in row if len(g)]
            for tag in nested:
                if tag not in offenders:
                    offenders.append(tag)
    if offenders:
        raise UnusableDataset(
            f"{path.name} has repeated or nested element(s) {offenders} inside "
            "each record, which is a second table rather than a column. "
            "Avaloka refuses rather than keeping one and dropping the rest.")

    for parser in ("lxml", "etree"):
        try:
            return pd.read_xml(path, parser=parser)
        except ImportError:
            continue                      # lxml absent: fall through to etree
    raise UnusableDataset(f"{path.name} could not be parsed as XML.")


def _read_orc(path: Path) -> pd.DataFrame:
    """Read an ORC file.

    Declared supported and readable by nothing: the app has no ORC connector,
    and here the binary container fell through to the delimiter sniffer. On a
    small file that produced a one-column frame named ``ORC`` -- the file's
    magic bytes -- and on a larger one a ``ValueError``. The failure mode
    depended on the bytes, which is its own problem.

    ``pyarrow`` reads ORC and is already one of the CLI's declared
    dependencies, so this needs nothing new.
    """
    try:
        return pd.read_orc(path)
    except ImportError as exc:            # pragma: no cover - pyarrow is declared
        raise UnusableDataset(
            f"reading {path.name} needs pyarrow, which is a declared dependency "
            f"of this package but is not importable: {exc}") from exc
    except Exception as exc:
        raise UnusableDataset(
            f"{path.name} is not a readable ORC file: {exc}") from exc


def _read_avro(path: Path) -> pd.DataFrame:
    """Read an Avro container.

    The one declared format that genuinely needs a library the CLI does not
    ship: ``pyarrow`` has no Avro reader, so this is behind an optional import
    that fails with the install command rather than a traceback. Previously the
    delimiter sniffer accepted the container and returned columns taken from
    the binary schema header, which then appeared in the generated report.
    """
    try:
        import fastavro
    except ImportError as exc:
        raise UnusableDataset(
            f"reading {path.name} needs an Avro reader, which is not among this "
            "package's runtime dependencies. Install it with: "
            "pip install 'avaloka[formats]'  (or: pip install fastavro)"
        ) from exc
    try:
        with path.open("rb") as handle:
            records = list(fastavro.reader(handle))
    except Exception as exc:
        raise UnusableDataset(
            f"{path.name} is not a readable Avro container: {exc}") from exc
    if not records:
        raise UnusableDataset(f"{path.name} contains no Avro records.")
    offenders = _repeated_groups(records)
    if offenders:
        raise UnusableDataset(
            f"{path.name} has repeated group(s) {offenders} inside each record, "
            "which is a second table rather than a column.")
    return pd.json_normalize(records, sep=NESTED_SEPARATOR)


def _sniff_delimiter(path: Path) -> str:
    """Pick the most likely delimiter from the header line (',', ';', '\\t', '|')."""
    compression = _pandas_compression(path)
    if compression:
        # The header pandas will parse, not the compressed bytes: sniffing
        # those gave a different delimiter from one write to the next.
        from pandas.io.common import get_handle

        with get_handle(path, "r", compression=compression, errors="replace") as handles:
            header = handles.handle.readline()
    else:
        with path.open("r", errors="replace") as fh:
            header = fh.readline()
    candidates = {d: header.count(d) for d in [",", ";", "\t", "|"]}
    best = max(candidates, key=candidates.get)
    return best if candidates[best] > 0 else ","


# --------------------------------------------------------------------------
# Null-like words: None, NA, N/A, null ...
#
# pandas turns a fixed list of words into missing values the moment it reads a
# CSV. That is right for ``amount = NA`` and wrong for ``payment_method = None``,
# which is a real category: its rows left every group-by and were reported as
# missing from a column that had no gaps.
#
#   An empty cell is always missing.
#   A null-like word is MISSING in a typed column and a LABEL in a text column.
#
# The rule, the word list and the mechanism are file_handler/null_policy.py's;
# read that file for the reasoning. This is a second copy, because the CLI is
# standalone and must not import file_handler or app. What can drift is the
# word list, the text-column decision and the sniff depth. One table of cases,
# tests/shared_cases/null_word_labels.py, is read by both implementations, and
# tests/test_cli_null_policy_parity.py compares what the two return for each
# case: change a rule here or there and it fails.
#
# ONE DELIBERATE DIFFERENCE: dates. The rule says a null-like word in a date
# column is missing, but pandas reads dates from a CSV as strings, so a reader
# that asks only "did pandas type it?" calls a date column text and keeps its
# NA gaps as labels. Here that is not harmless: stats.infer_role recognises a
# date column by how much of it parses, so a tenth of the cells reading "NA"
# turns the column categorical and the planner loses its temporal split. A
# column that stats would read as dates therefore counts as typed.
#
# Do not "simplify" this to keep_default_na=False. That keeps the labels and
# breaks every numeric column that writes its gaps as NA: it loads as text.
# Here a column keeps its null-like words only when pandas, left to its
# defaults, could not type it and it holds at least one real string.
# --------------------------------------------------------------------------

#: The strings pandas reads as missing by default, minus the empty string. A
#: literal, so the policy does not silently follow a pandas upgrade.
NULL_WORDS = frozenset({
    "#N/A", "#N/A N/A", "#NA", "-1.#IND", "-1.#QNAN", "-NaN", "-nan",
    "1.#IND", "1.#QNAN", "<NA>", "N/A", "NA", "NULL", "NaN", "None",
    "n/a", "nan", "null",
})

#: Where a CSV read leaves its own arguments on the frame it returns.
_READ_ATTR = "avaloka_csv_read"

#: How many rows are read to tell text columns from typed ones. A column that
#: looks typed in these rows and holds real text further down is treated as
#: typed, so its null-like words are lost as they were before.
CSV_SNIFF_ROWS = 20000


def _is_text_dtype(dtype) -> bool:
    """Whether pandas left a column untyped. pandas 2 reads text as ``object``;
    pandas 3 reads it as its ``str`` dtype, and asking only ``!= object`` there
    calls every text column typed and loses every label."""
    return dtype == object or isinstance(dtype, pd.StringDtype)


def _csv_text_columns(head: pd.DataFrame) -> list:
    """The columns of a default-read sample whose null-like words are labels."""
    text = []
    for position in range(len(head.columns)):
        series = head.iloc[:, position]
        if not _is_text_dtype(series.dtype):
            continue                      # pandas typed it: numbers, booleans
        present = series.dropna()
        if not any(isinstance(cell, str) and cell.strip() for cell in present.tolist()):
            continue                      # no real string: nothing says these are labels
        if _looks_like_dates(present):
            continue                      # dates written as text: typed, see above
        text.append(head.columns[position])
    return text


def _read_csv_keeping_labels(path: Path, **kwargs):
    """``pd.read_csv`` under the rule above: a sniff, then one full read.

    pandas has to be told which strings are missing before it reads, so the
    first CSV_SNIFF_ROWS rows are read with its defaults to find the text
    columns, and the full read then gets a per-column list of missing strings:
    only "" for a text column, the whole default list for every other.
    """
    head = pd.read_csv(path, nrows=CSV_SNIFF_ROWS, **kwargs)
    text = _csv_text_columns(head)
    if not text:
        # Nothing to keep: exactly the read pandas always did.
        frame = pd.read_csv(path, **kwargs)
        frame.attrs[_READ_ATTR] = {"keep_default_na": True, "na_values": None}
        return frame
    every_word = sorted(NULL_WORDS | {""})
    missing = {column: ([""] if column in text else every_word) for column in head.columns}
    frame = pd.read_csv(path, keep_default_na=False, na_values=missing, **kwargs)
    frame.attrs[_READ_ATTR] = {"keep_default_na": False, "na_values": missing}
    return frame


def _read_csv(path: Path, delimiter: str):
    """Read a CSV, tolerating non-UTF-8 exports (common in real-world data).

    The arguments of the read that succeeded are left on the frame, under
    ``frame.attrs[_READ_ATTR]``, for load_dataset to move onto the handle.
    """
    for encoding in ("utf-8", "utf-8-sig", "latin-1"):
        try:
            frame = _read_csv_keeping_labels(path, sep=delimiter, encoding=encoding)
        except (UnicodeDecodeError, UnicodeError):
            continue
        frame.attrs[_READ_ATTR].update(sep=delimiter, encoding=encoding, encoding_errors=None)
        return frame
    # Last resort: replace undecodable bytes rather than crash the mission.
    frame = _read_csv_keeping_labels(path, sep=delimiter, encoding="utf-8",
                                     encoding_errors="replace")
    frame.attrs[_READ_ATTR].update(sep=delimiter, encoding="utf-8", encoding_errors="replace")
    return frame


def load_dataset(source: str) -> DatasetHandle:
    """Load a tabular dataset from a local CSV or Parquet file."""
    path = Path(source).expanduser()
    if not path.exists():
        raise FileNotFoundError(
            f"Data source not found: {source!r}. Supported: local CSV, TSV, "
            "JSON, XML, Parquet, ORC, Avro and Excel files; database and "
            "object-storage connectors are planned."
        )

    suffix = path.suffix.lower()
    delimiter: str | None = None
    if suffix in {".parquet", ".pq"}:
        frame = pd.read_parquet(path)
        fmt = "parquet"
    elif suffix in {".csv", ".tsv", ".txt"}:
        refuse_binary_text(path)
        delimiter = "\t" if suffix == ".tsv" else _sniff_delimiter(path)
        frame = _read_csv(path, delimiter)
        fmt = "csv"
    elif suffix == ".json":
        frame, fmt = _read_json(path), "json"
    elif suffix == ".xml":
        frame, fmt = _read_xml(path), "xml"
    elif suffix == ".orc":
        frame, fmt = _read_orc(path), "orc"
    elif suffix == ".avro":
        frame, fmt = _read_avro(path), "avro"
    elif suffix in {".xlsx", ".xlsm", ".xls"}:
        # Spreadsheets are how plans, trackers and hand-maintained data actually
        # arrive. Falling through to the CSV attempt below produced
        # "Unsupported or unreadable data source", which reads like the file is
        # broken rather than like the CLI cannot open it.
        frame, fmt = _read_excel(path), "excel"
    else:
        # Last-ditch attempt: try CSV, then parquet.
        refuse_binary_text(path)
        try:
            delimiter = _sniff_delimiter(path)
            frame = _read_csv(path, delimiter)
            fmt = "csv"
        except Exception as exc:  # pragma: no cover - defensive
            raise ValueError(
                f"Unsupported or unreadable data source {source!r}: {exc}. "
                "Supported formats: CSV, TSV, JSON, XML, Parquet, ORC, Avro, "
                "Excel (.xlsx/.xlsm/.xls)."
            ) from exc

    _reject_unusable(frame, path, fmt)
    # What was read, and how. Taken off the frame so it does not travel into
    # every copy of it (and into the Parquet metadata of the prepared data).
    if fmt == "csv":
        read = {"kind": "csv", **frame.attrs.pop(_READ_ATTR)}
    elif fmt == "excel":
        read = {"kind": "excel", "sheet_name": frame.attrs.get("sheet_name"),
                "header_row": frame.attrs.get("header_row"),
                "na_values": frame.attrs.pop("na_values", None)}
    else:
        read = {"kind": fmt}
    # Normalise obvious all-empty / unnamed columns from dirty exports.
    frame = frame.dropna(axis=1, how="all")

    return DatasetHandle(
        frame=frame,
        source=str(path),
        fmt=fmt,
        sha256=_sha256(path),
        n_rows=int(frame.shape[0]),
        n_cols=int(frame.shape[1]),
        delimiter=delimiter,
        read=read,
    )
