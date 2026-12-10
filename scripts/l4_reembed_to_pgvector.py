#!/usr/bin/env python3
"""Re-embed exported Layer 4 (Milvus) records into the pgvector backend.

Milvus support was removed from Avaloka, so this script does not talk to
Milvus. A deployment that had Milvus enabled exports its rows to JSONL with a
a few lines of the Milvus Python client (docs/upgrade-l4-pgvector.md), then runs this script, which embeds each row's
``content`` with the CURRENT embedding model and writes it to the pgvector
table (MEMORY_L4_BACKEND=pgvector). The old vectors are never copied: they came
from whichever provider was configured then (often OpenAI) and are noise next
to a local model's query vectors.

Export format: one JSON object per line.

  content      required   the text (cut to 2000 characters on insert)
  session_id   the scope key the row was filed under, e.g. "<user>#thread:<id>"
               (what a Milvus row already has: use this when you can), OR
  user_id + thread_id   from which the thread key is built (memory_scope.thread_key)
  timestamp    optional   unix seconds; kept, so a time-window search still works
  notebook_id, agent_role, cell_id, artifact_ref   optional, kept

Exporting from a running Milvus is done by the operator, with that deployment's own
Milvus client, not by this script: the short recipe is in docs/upgrade-l4-pgvector.md
(it was not run against a live Milvus when it was written). Fields to export:
session_id, content, timestamp, notebook_id, agent_role, cell_id, artifact_ref.

Run::

    python scripts/l4_reembed_to_pgvector.py l4_export.jsonl --dry-run
    python scripts/l4_reembed_to_pgvector.py l4_export.jsonl

Idempotent: a row whose (session_id, content) is already in the table is
skipped, as is a repeat inside the file, so a run that stopped half-way is
finished by running it again. Embedding stays local unless EMBEDDING_PROVIDER=openai
is set (as everywhere in Avaloka). A row that cannot be embedded (the embedder
falls back to a zero vector) is counted as failed and NOT written.

Database: MEMORY_L4_PGVECTOR_URL, else POSTGRES_URL (or --url); table
MEMORY_L4_TABLE or --table; dimension MEMORY_L4_VECTOR_DIM / EMBEDDING_TARGET_DIM.
Exit status: 0 when nothing failed, 1 when a row was invalid or could not be
embedded or written, 2 when the store is unusable.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from collections import defaultdict
from pathlib import Path
from typing import Any, Dict, Iterator, List, Optional, Tuple

REPO_ROOT = Path(__file__).resolve().parents[1]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))


def read_records(path: str) -> Iterator[Tuple[int, Optional[Dict[str, Any]], str]]:
    """(line number, record or None, problem) for each non-blank line."""
    from app.services.memory_scope import thread_key
    with (sys.stdin if path == "-" else open(path, encoding="utf-8")) as fh:
        for n, line in enumerate(fh, 1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except ValueError as exc:
                yield n, None, f"not JSON ({exc})"
                continue
            if not isinstance(row, dict):
                yield n, None, "not a JSON object"
                continue
            content = row.get("content")
            if not isinstance(content, str) or not content.strip():
                yield n, None, "no content"
                continue
            key = row.get("session_id")
            if not key and row.get("user_id") and row.get("thread_id"):
                key = thread_key(str(row["user_id"]), str(row["thread_id"]))
            if not key:
                yield n, None, "no session_id (or user_id and thread_id)"
                continue
            ts = row.get("timestamp")
            yield n, {"session_id": str(key), "content": content,
                      "ts": int(ts) if isinstance(ts, (int, float)) and ts > 0 else None,
                      "notebook_id": row.get("notebook_id"), "agent_role": row.get("agent_role"),
                      "cell_id": row.get("cell_id"), "artifact_ref": row.get("artifact_ref")}, ""


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("export", help="JSONL file of exported Layer 4 rows ('-' for stdin)")
    ap.add_argument("--dry-run", action="store_true",
                    help="count what would be written; embed nothing, write nothing, create nothing")
    ap.add_argument("--batch-size", type=int, default=64, help="rows embedded and inserted per transaction")
    ap.add_argument("--url", default=None, help="postgresql:// URL (default: MEMORY_L4_PGVECTOR_URL, POSTGRES_URL)")
    ap.add_argument("--table", default=None, help="table (default: MEMORY_L4_TABLE or l4_episodic_insights)")
    args = ap.parse_args(argv)
    if args.batch_size < 1:
        ap.error("--batch-size must be at least 1")

    from app.services.db.pgvector_backend import PgVectorEpisodicBackend
    backend = PgVectorEpisodicBackend(url=args.url, table=args.table)

    counts = defaultdict(int)
    todo: List[Dict[str, Any]] = []
    seen: set = set()
    for n, rec, problem in read_records(args.export):
        counts["read"] += 1
        if rec is None:
            counts["invalid"] += 1
            print(f"line {n}: skipped, {problem}", file=sys.stderr)
            continue
        h = hashlib.sha256(f"{rec['session_id']}\x00{rec['content'][:2000]}".encode()).hexdigest()
        if h in seen:
            counts["duplicate_in_file"] += 1
            continue
        seen.add(h)
        todo.append(rec)

    if args.dry_run:
        # Look, never touch: an absent table means nothing is stored yet.
        try:
            import psycopg.errors
            for key in sorted({r["session_id"] for r in todo}):
                try:
                    have = backend.existing_content_hashes(key)
                except psycopg.errors.UndefinedTable:
                    have = set()
                for r in [r for r in todo if r["session_id"] == key]:
                    if hashlib.md5(r["content"][:2000].encode()).hexdigest() in have:
                        counts["already_present"] += 1
                    else:
                        counts["would_insert"] += 1
        except Exception as exc:
            print(f"dry run could not read the table ({type(exc).__name__}); counting every row as new",
                  file=sys.stderr)
            counts["would_insert"] = len(todo) - counts["already_present"]
        _report(counts, dry=True)
        return 1 if counts["invalid"] else 0

    if not backend.connect():
        print(f"pgvector Layer 4 store is unusable: {backend.disabled_reason or 'not reachable'}", file=sys.stderr)
        return 2

    from app.services.embedding_utils import embed_text
    have_by_key: Dict[str, set] = {}
    batch: List[Dict[str, Any]] = []

    def flush() -> None:
        if not batch:
            return
        try:
            counts["inserted"] += backend.insert_many(batch)
        except Exception as exc:
            counts["failed"] += len(batch)
            print(f"batch of {len(batch)} not written: {exc}", file=sys.stderr)
        batch.clear()

    for rec in todo:
        have = have_by_key.get(rec["session_id"])
        if have is None:
            have = have_by_key[rec["session_id"]] = backend.existing_content_hashes(rec["session_id"])
        if hashlib.md5(rec["content"][:2000].encode()).hexdigest() in have:
            counts["already_present"] += 1
            continue
        try:
            vec = embed_text(rec["content"], target_dim=backend.vector_dim)
        except Exception as exc:
            vec = None
            print(f"embedding failed: {exc}", file=sys.stderr)
        if not vec or not any(vec):
            counts["failed"] += 1
            continue
        batch.append({**rec, "vector": vec})
        if len(batch) >= args.batch_size:
            flush()
    flush()
    _report(counts, dry=False)
    return 1 if counts["invalid"] or counts["failed"] else 0


def _report(counts, dry: bool) -> None:
    names = ["read", "invalid", "duplicate_in_file", "already_present",
             "would_insert" if dry else "inserted", "failed"]
    print(("DRY RUN " if dry else "") + " ".join(f"{k}={counts[k]}" for k in names))


if __name__ == "__main__":
    sys.exit(main())
