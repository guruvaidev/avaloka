"""The run ledger: append-only, hash-chained, and it refuses to be rewritten.

Every attempt at a cell is a line here: the request, a refusal, the probe, each
trial, each infrastructure retry, the spend, the verdict. A score with no ledger
entry for the attempt that produced it is not a score. There is no ``update`` and
no ``delete``; the only write is ``append``.

Tamper-*evident*, not tamper-proof: each line carries the hash of the previous one,
and a sidecar file holds the head. Editing or removing a line breaks the chain;
truncating the tail disagrees with the sidecar. Someone who rewrites the ledger
*and* the sidecar *and* every later hash is not stopped, but is not silent either.
"""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator, Optional

KINDS = frozenset({
    "cell_requested", "cell_refused", "probe", "attempt_started", "trial",
    "infra_retry_dropped", "attempt_finished", "spend", "cell_completed",
    "cell_void", "budget_stop", "note",
})
GENESIS = "0" * 64


class LedgerTampered(RuntimeError):
    """The chain does not verify; nothing more is appended until a human looks."""


class LedgerError(RuntimeError):
    pass


def _canon(body: dict[str, Any]) -> str:
    return json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)


def _digest(prev: str, body: dict[str, Any]) -> str:
    return hashlib.sha256((prev + _canon(body)).encode("utf-8")).hexdigest()


def _lines(path: Path) -> Iterator[dict[str, Any]]:
    with path.open("r", encoding="utf-8") as fh:
        for raw in fh:
            if raw.strip():
                yield json.loads(raw)


def verify(path: Path) -> list[str]:
    """Problems found, empty if the ledger is intact. Never raises on a bad ledger."""
    path = Path(path)
    if not path.exists():
        return []
    problems: list[str] = []
    prev, expect_seq = GENESIS, 0
    try:
        entries = list(_lines(path))
    except (ValueError, OSError) as exc:
        return [f"unreadable: {type(exc).__name__}"]
    for entry in entries:
        body = {k: v for k, v in entry.items() if k not in ("hash",)}
        if entry.get("seq") != expect_seq:
            problems.append(f"line {expect_seq}: sequence is {entry.get('seq')!r}, expected {expect_seq}")
        if entry.get("prev") != prev:
            problems.append(f"seq {entry.get('seq')}: prev hash does not match the line before it")
        if entry.get("hash") != _digest(entry.get("prev", ""), {k: v for k, v in body.items()}):
            problems.append(f"seq {entry.get('seq')}: content does not match its hash")
        prev, expect_seq = entry.get("hash", ""), expect_seq + 1
    head = _head_path(path)
    if head.exists():
        try:
            recorded = json.loads(head.read_text())
        except ValueError:
            recorded = {}
        if recorded.get("seq") != (entries[-1]["seq"] if entries else -1) \
                or recorded.get("hash") != (entries[-1]["hash"] if entries else GENESIS):
            problems.append("head sidecar disagrees with the ledger tail (lines removed or replaced)")
    elif entries:
        problems.append("head sidecar is missing")
    return problems


def _head_path(path: Path) -> Path:
    return path.with_name(path.name + ".head")


class RunLedger:
    """Open for append. Opening verifies the chain and refuses a broken one."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        problems = verify(self.path)
        if problems:
            raise LedgerTampered("; ".join(problems[:3]))

    def entries(self) -> list[dict[str, Any]]:
        return list(_lines(self.path)) if self.path.exists() else []

    def append(self, kind: str, **fields: Any) -> dict[str, Any]:
        if kind not in KINDS:
            raise LedgerError(f"unknown ledger kind {kind!r}; known: {sorted(KINDS)}")
        reserved = {"seq", "prev", "hash", "ts", "kind"} & set(fields)
        if reserved:
            raise LedgerError(f"reserved field(s) {sorted(reserved)}")
        with self.path.open("a+", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            try:
                # re-verify under the lock: another process may have appended
                problems = verify(self.path)
                if problems:
                    raise LedgerTampered("; ".join(problems[:3]))
                fh.seek(0)
                last: Optional[dict[str, Any]] = None
                for raw in fh:
                    if raw.strip():
                        last = json.loads(raw)
                seq = 0 if last is None else last["seq"] + 1
                prev = GENESIS if last is None else last["hash"]
                body = {"seq": seq, "ts": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                        "kind": kind, "prev": prev, **fields}
                entry = {**body, "hash": _digest(prev, body)}
                fh.seek(0, os.SEEK_END)
                fh.write(json.dumps(entry, sort_keys=True, default=str) + "\n")
                fh.flush()
                os.fsync(fh.fileno())
                _head_path(self.path).write_text(json.dumps({"seq": seq, "hash": entry["hash"]}))
            finally:
                fcntl.flock(fh.fileno(), fcntl.LOCK_UN)
        return entry

    # -- queries the runner needs ------------------------------------------------
    def attempts_for(self, cell_id: str) -> list[dict[str, Any]]:
        return [e for e in self.entries() if e.get("cell_id") == cell_id and e["kind"] == "attempt_started"]

    def completed(self, cell_id: str) -> bool:
        return any(e.get("cell_id") == cell_id and e["kind"] == "cell_completed" for e in self.entries())

    def retried_keys(self, cell_id: str) -> set[str]:
        return {e["trial_key"] for e in self.entries()
                if e.get("cell_id") == cell_id and e["kind"] == "infra_retry_dropped"}
