"""The question behind a follow-up that only changes the scope.

"give me on entire dataset" asks for no analysis of its own; it means the
question before it, on the whole file. Code that reads only the last user
message (the script a scheduled or Ray turn writes when the coder wrote none)
would otherwise analyse nothing, or the wrong thing.
"""
from __future__ import annotations

import re
from typing import Iterable

_SCOPE_ONLY_RE = re.compile(
    r"\b(entire|whole|full|complete)\s+(data\s?set|data|file|table)\b|\ball (the )?(rows|data)\b", re.I)
_MAX_FOLLOWUP_CHARS = 80


def is_scope_only(text: str) -> bool:
    t = (text or "").strip()
    return bool(t) and len(t) <= _MAX_FOLLOWUP_CHARS and bool(_SCOPE_ONLY_RE.search(t))


def carried_question(text: str, earlier_user_texts: Iterable[str]) -> str:
    """``text`` itself, or the latest earlier user question when ``text`` is scope-only.

    ``earlier_user_texts`` is oldest first and may include ``text`` itself.
    """
    if not is_scope_only(text):
        return (text or "").strip()
    for prev in reversed([str(p or "").strip() for p in earlier_user_texts]):
        if prev and prev != text.strip() and not _SCOPE_ONLY_RE.search(prev):
            return prev
    return text.strip()
