"""Which lane a chat turn's dataset belongs to, from its true size.

The CLI sizes a job before touching it (:mod:`avaloka.workload`: online,
sampled_online, batch). The API had no such step: whether a turn read the whole
file or a few rows was whatever the session's stored fidelity said, and the
disclosure counted the rows kept for the UI preview (``PREVIEW_RESPONSE_ROWS``)
instead of the rows the run read. A 50,000-row file on "Quick Sample" was
analysed, and described, as 500 rows.

This module holds the arithmetic only: it reads counts and byte sizes, never a
column name or a value, so what it logs is safe to keep.
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import Any, Mapping, Optional

from avaloka.workload import Lane, SAMPLED_MAX_BYTES, SAMPLED_MAX_ROWS, classify

logger = logging.getLogger(__name__)

#: Files the API writes as the input of a partial run. A run pointed at one of
#: these read a subset of the dataset whatever its fidelity label says.
STAND_IN_NAMES = ("sample_input.csv", "streamed_head.csv")

#: Counting lines is a read of the whole file; a stand-in is bounded by the
#: sampler's payload budget, so anything bigger than this is not one.
_COUNT_MAX_BYTES = 256 * 1024 * 1024


def is_stand_in(path: Any, sample_path: Any = None) -> bool:
    """True when ``path`` is a head or sample file rather than the dataset."""
    if not path:
        return False
    p = Path(str(path))
    return p.name in STAND_IN_NAMES or bool(sample_path and p == Path(str(sample_path)))


def rows_in_local_csv(path: Any) -> Optional[int]:
    """Data rows in a small local CSV (lines minus the header), else None."""
    if not path:
        return None
    try:
        p = Path(str(path))
        if not p.is_file() or p.stat().st_size > _COUNT_MAX_BYTES:
            return None
        lines = 0
        last = b""
        with p.open("rb") as fh:
            for chunk in iter(lambda: fh.read(1 << 20), b""):
                lines += chunk.count(b"\n")
                last = chunk[-1:]
        if last and last != b"\n":
            lines += 1
        return max(0, lines - 1)
    except OSError:
        return None


def estimated_total_rows(file_bytes: int, bytes_per_row: Any) -> Optional[int]:
    """A floor for a file's rows from its size and the sampler's bytes per row.

    ``bytes_per_row`` is measured in memory, which is never smaller than the
    row's bytes on disk, so the quotient under-counts rather than over-counts:
    callers say "at least about".
    """
    try:
        bpr = float(bytes_per_row)
    except (TypeError, ValueError):
        return None
    if file_bytes > 0 and bpr > 0:
        return int(file_bytes / bpr)
    return None


def lane_of(total_rows: Optional[int], file_bytes: int, *, estimated: bool = False) -> Lane:
    """The lane for a dataset of this true size (rows dominate, bytes back them)."""
    return classify(int(total_rows or 0), int(file_bytes or 0), estimated=estimated).lane


def is_big(total_rows: Optional[int], file_bytes: int) -> bool:
    """Beyond what an interactive turn should wait for: the batch lane."""
    return lane_of(total_rows, file_bytes) is Lane.BATCH


def lane_for_session(sess: Mapping[str, Any], total_rows: Optional[int]) -> Lane:
    """Lane of a session's dataset, from its exact row count and file bytes.

    ``total_rows`` is the measured count (None when only a head was read). With
    no count the bytes decide alone, so an unmeasured large file is never taken
    for a small one.
    """
    file_bytes = int(sess.get("file_size_bytes") or 0)
    if total_rows is None and file_bytes <= 0:
        return Lane.SAMPLED_ONLINE  # nothing known: do not promise a full live run
    lane = lane_of(total_rows, file_bytes)
    logger.info("[lane] rows=%s bytes=%s -> %s", total_rows, file_bytes, lane.value)
    return lane


__all__ = [
    "Lane", "SAMPLED_MAX_BYTES", "SAMPLED_MAX_ROWS", "STAND_IN_NAMES",
    "estimated_total_rows", "is_big", "is_stand_in", "lane_for_session", "lane_of",
    "rows_in_local_csv",
]
