"""How code reaches the executor and how results come back to the model.

Pure functions, so they can be tested without a container. The rules:
what the model wrote is what runs; printed output is never thrown away; an
earlier result is the object itself, never a path to it; and every result says
how many rows there were, so a partial answer cannot pass for a whole one.
"""
from __future__ import annotations

import base64
import json
import re
from pathlib import Path
from typing import Any, Mapping

RESULT_MARKER = "__RESULT__:"
MONGO_DEFAULT_LIMIT = 10_000
SAMPLE_ROWS = 5
_MAX_CELL_CHARS = 200
_MAX_STDOUT_BYTES = 20_000
_ENV_PREFIX = "env_"


def write_env(work_dir: Path, env: Mapping[str, Any]) -> str:
    """Store earlier results as JSON in the executor's directory; return the file name."""
    payload = json.dumps(dict(env), default=str, ensure_ascii=False)
    import hashlib
    name = _ENV_PREFIX + hashlib.sha256(payload.encode("utf-8")).hexdigest()[:16] + ".json"
    (Path(work_dir) / name).write_text(payload, encoding="utf-8")
    return name


def build_exec_script(code: str, env_file: str) -> str:
    """A script that runs ``code`` byte for byte, with earlier results as variables.

    The code travels base64-encoded: pasted into a quoted string, its backslashes
    were interpreted before it ran, so a ``\\n`` broke the program and a regex
    ``\\b`` silently matched nothing.
    """
    blob = base64.b64encode(code.encode("utf-8")).decode("ascii")
    return (
        "import base64, json\n"
        f"with open({env_file!r}, encoding='utf-8') as _f:\n"
        "    _env = json.load(_f)\n"
        f"exec(compile(base64.b64decode({blob!r}).decode('utf-8'), 'tool_code', 'exec'), _env)\n"
    )


def _clip(text: str, limit: int) -> str:
    raw = text.encode("utf-8")
    if len(raw) <= limit:
        return text
    half = limit // 2
    return (raw[:half].decode("utf-8", "ignore") + f"\n...[{len(raw) - limit} bytes of output omitted]...\n"
            + raw[-half:].decode("utf-8", "ignore"))


def parse_exec_output(output: str) -> Any:
    """The value after the marker; without one, the printed output itself."""
    match = re.search(re.escape(RESULT_MARKER) + r"(.*)$", output, re.DOTALL)
    if match:
        body = match.group(1).strip()
        try:
            return json.loads(body)
        except json.JSONDecodeError:
            return _clip(f"(text after {RESULT_MARKER} is not JSON)\n{body}", _MAX_STDOUT_BYTES)
    if not output.strip():
        return f"(the code ran and printed nothing; print {RESULT_MARKER} and then the result)"
    return _clip(f"(no {RESULT_MARKER} marker; this is everything the code printed)\n{output}",
                 _MAX_STDOUT_BYTES)


def with_mongo_default_limit(query: str) -> tuple[str, bool]:
    """Give a MongoDB query with no ``limit`` a high one, one past the cap.

    The reference tool returns five documents when no limit is given, and says
    nothing. Text that is not a Mongo query object is returned unchanged.
    """
    try:
        parsed = json.loads(query)
    except (TypeError, ValueError):
        return query, False
    if not isinstance(parsed, dict) or "collection" not in parsed or parsed.get("limit") is not None:
        return query, False
    parsed["limit"] = MONGO_DEFAULT_LIMIT + 1
    return json.dumps(parsed), True


def _kind(value: Any) -> str:
    return "null" if value is None else type(value).__name__


def _columns(rows: list) -> list[str]:
    seen: dict[str, str] = {}
    for row in rows[:1000]:
        if isinstance(row, dict):
            for key, value in row.items():
                if seen.get(key) in (None, "null"):
                    seen[key] = _kind(value)
    return [f"{k}:{t}" for k, t in seen.items()]


def _short(row: Any) -> Any:
    if isinstance(row, dict):
        return {k: (v[:_MAX_CELL_CHARS] + "…" if isinstance(v, str) and len(v) > _MAX_CELL_CHARS else v)
                for k, v in row.items()}
    if isinstance(row, str) and len(row) > _MAX_CELL_CHARS:
        return row[:_MAX_CELL_CHARS] + "…"
    return row


def describe_result(key: str, value: Any, *, max_bytes: int, more_rows_exist: bool = False) -> str:
    """What the model reads about a successful result.

    A list states its row count, columns and types. When it is too large for the
    prompt the model gets five sample rows, never a slice of the whole blob; the
    complete value is bound to ``key`` in execute_python.
    """
    serialized = json.dumps(value, default=str, ensure_ascii=False)
    fits = len(serialized.encode("utf-8")) <= max_bytes
    head = f"result_key={key}"
    if isinstance(value, list):
        note = "; more rows exist than were returned, narrow or aggregate the query" if more_rows_exist else ""
        head += f"; total_rows={'unknown' if more_rows_exist else len(value)}; returned_rows={len(value)}{note}"
        columns = _columns(value)
        if columns:
            head += f"; columns: {', '.join(columns)}"
    if fits:
        return f"{head}; result={serialized}"
    if isinstance(value, list):
        sample = json.dumps([_short(r) for r in value[:SAMPLE_ROWS]], default=str, ensure_ascii=False)
        body = f"first {min(SAMPLE_ROWS, len(value))} rows: {_clip(sample, max_bytes)}"
    else:
        body = f"preview: {_clip(serialized, max_bytes)}"
    return (f"{head}; too large to show ({len(serialized.encode('utf-8'))} bytes). The complete value is "
            f"the variable {key} in execute_python. {body}")
