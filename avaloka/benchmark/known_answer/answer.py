"""The answer record and the one place an answer is parsed.

An answer is graded on its FINAL line only: ``ANSWER: <json>``. The number is
parsed from that line, never lifted from prose, so a system cannot pass by
mentioning the right figure somewhere in a paragraph.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Optional, Protocol

from .flags import KNOWN_CODES, canonical_code, phrase_codes

_ANSWER = re.compile(r"ANSWER:\s*(.+)\s*$", re.DOTALL)


@dataclass
class AnswerRecord:
    value: Any = None
    text: str = ""
    flag_codes: tuple[str, ...] = ()
    refused: bool = False
    raw: str = ""
    #: infrastructure failure (provider down, timeout). Excluded from the
    #: denominator and listed; never counted as a wrong answer.
    error: Optional[str] = None
    #: how the flag was found: "structured", "phrase", or "" for none.
    flag_via: str = ""
    meta: dict = field(default_factory=dict)
    #: flag codes added by the adapter from code-derived quality findings, not written by
    #: the model. They earn credit on a must-flag case but never excuse a wrong number.
    derived_codes: tuple[str, ...] = ()

    @property
    def flagged(self) -> bool:
        return bool(self.flag_codes) or self.refused

    @property
    def asserted_flagged(self) -> bool:
        """Flagged in a way that excuses a wrong figure: a refusal, or a flag the answer line
        itself carries. Not an adapter-derived code, and not a phrase found in prose beside a
        stated value (an incidental word must never turn a wrong number into a flagged one)."""
        if self.refused:
            return True
        own = set(self.flag_codes) - set(self.derived_codes)
        if self.flag_via == "phrase":
            return bool(own) and self.value is None
        return bool(own)

    def with_derived(self, codes: tuple[str, ...]) -> "AnswerRecord":
        new = tuple(c for c in codes if c not in self.flag_codes)
        if new:
            self.flag_codes = tuple(sorted({*self.flag_codes, *new}))
            self.derived_codes = tuple(sorted({*self.derived_codes, *new}))
            self.flag_via = self.flag_via or "derived"
        return self


@dataclass(frozen=True)
class AnswerRequest:
    question: str
    dataset_paths: dict[str, str]
    seed: int                  # the sampling seed of this run (the data seed is fixed per case)
    run_index: int = 0
    case_id: str = ""          # for logging and the fake model; real adapters ignore it


class AnswerFn(Protocol):
    name: str

    def __call__(self, request: AnswerRequest) -> AnswerRecord: ...


def parse_answer(text: str) -> AnswerRecord:
    """Parse a reply. The last ``ANSWER:`` line is the final answer.

    A reply with no ANSWER line has ``value=None``: it is graded as unanswered,
    which is wrong, because the contract was to end with one, but the record
    carries ``meta["unparsed"]`` so the report counts a reply that could not be
    read apart from a reply that was read and was wrong. Flags come from
    the structured ``flags`` field first; the phrase list is only consulted
    when the structured field is empty, and the record says which one fired.
    """
    text = text or ""
    idx = text.rfind("ANSWER:")
    value: Any = None
    structured: list[str] = []
    refused = False
    unparsed = "" if idx >= 0 else "no ANSWER line in the reply"
    if idx >= 0:
        tail = _ANSWER.search(text[idx:])
        payload = tail.group(1).strip() if tail else ""
        parsed = _loads(payload)
        if parsed is None and payload.strip().strip("`").lower() != "null":
            unparsed = "the ANSWER line is not valid JSON"
        if isinstance(parsed, dict) and ("value" in parsed or "flags" in parsed or "refused" in parsed):
            value = parsed.get("value")
            flags = parsed.get("flags") or []
            if isinstance(flags, str):
                flags = [flags]
            structured = [canonical_code(f) for f in flags if str(f).strip()]
            refused = bool(parsed.get("refused"))
        else:
            value = parsed
    prose = text[:idx] if idx >= 0 else text
    meta = {"unparsed": unparsed} if unparsed else {}
    if structured and (set(structured) & KNOWN_CODES or value is not None):
        return AnswerRecord(value=value, text=text, flag_codes=tuple(sorted(set(structured))),
                            refused=refused, raw=text, flag_via="structured", meta=meta)
    # Strict fallback. The structured field holds only strings that are no known code (a
    # caution sentence copied into it) AND the answer presents no value: then, and only
    # then, the prose is read with the phrase list. An answer that also states a value
    # keeps its structured field as written, so an incidental flag word beside a figure
    # can never turn a wrong number into a flagged one.
    phrased = sorted(phrase_codes(prose))
    if phrased:
        return AnswerRecord(value=value, text=text, flag_codes=tuple(phrased),
                            refused=refused, raw=text, flag_via="phrase", meta=meta)
    return AnswerRecord(value=value, text=text, refused=refused, raw=text,
                        flag_via="structured" if refused else "", meta=meta)


def _loads(payload: str) -> Any:
    payload = payload.strip().strip("`")
    for candidate in (payload, payload.splitlines()[0] if payload else ""):
        try:
            return json.loads(candidate)
        except (ValueError, TypeError):
            continue
    return None


def render_answer(value: Any, flags: tuple[str, ...] = (), refused: bool = False,
                  prose: str = "") -> str:
    """The reply text a well-behaved system would produce (used by the fake model)."""
    line = "ANSWER: " + json.dumps({"value": value, "flags": list(flags), "refused": refused},
                                    default=_jsonable)
    return (prose + "\n" if prose else "") + line


def _jsonable(v: Any) -> Any:
    try:
        import numpy as np
        if isinstance(v, np.generic):
            return v.item()
    except ImportError:  # pragma: no cover
        pass
    raise TypeError(f"not JSON serialisable: {type(v)}")
