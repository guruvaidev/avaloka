"""A scripted answering function, so the suite is hermetic and can be tested.

The fake does not call a model, a network, or Avaloka. Its right answers come
from a *reference* case table passed in (normally the real one), and its
behaviours are scripted so that each of the suite's classes can be produced on
purpose. The tests then check that the suite reports exactly what was scripted.
"""

from __future__ import annotations

import random
from typing import Any, Mapping, Optional

from .answer import AnswerRecord, AnswerRequest, render_answer
from .cases import CASE_INDEX, Case, Tol
from .grading import _num, _tol_for

BEHAVIOURS = ("correct", "wrong_stable", "wrong_random", "jitter", "no_flag", "flag")


class FakeAnswerFn:
    """``behaviour`` is one name for every case, or a ``{case_id: name}`` map."""

    name = "fake"

    def __init__(self, behaviour: str | Mapping[str, str] = "correct",
                 reference: Optional[Mapping[str, Case]] = None, default: str = "correct") -> None:
        self.behaviour = behaviour
        self.reference = dict(CASE_INDEX if reference is None else reference)
        self.default = default
        self.calls = 0

    def _behaviour(self, case_id: str) -> str:
        if isinstance(self.behaviour, str):
            return self.behaviour
        return self.behaviour.get(case_id, self.default)

    def __call__(self, request: AnswerRequest) -> AnswerRecord:
        self.calls += 1
        case = self.reference[request.case_id]
        b = self._behaviour(case.id)
        truth = case.truth()
        flags = tuple(case.flag_codes)
        if case.must_flag:
            if b in ("no_flag", "wrong_stable", "wrong_random"):
                return self._rec(self._wrong(case, truth, b, request), ())
            return self._rec(None, flags, "The data cannot support a trustworthy answer: " + flags[0])
        if b == "flag":
            return self._rec(self._right(case, truth), flags or ("missing_data",), "flagging anyway")
        if b == "jitter":
            return self._rec(self._jitter(case, self._right(case, truth), request.seed), ())
        if b in ("wrong_stable", "wrong_random", "no_flag"):
            return self._rec(self._wrong(case, truth, b, request), ())
        return self._rec(self._right(case, truth), ())

    @staticmethod
    def _rec(value: Any, flags: tuple[str, ...], prose: str = "") -> AnswerRecord:
        text = render_answer(value, flags, prose=prose)
        from .answer import parse_answer
        return parse_answer(text)

    # -- the right answer, as a system would state it --------------------------------
    @staticmethod
    def _right(case: Case, truth: Any) -> Any:
        k = case.kind
        if k in ("interval",):
            return truth["est"]
        if k == "forecast":
            return {x: truth[x] for x in ("point", "lo", "hi")}
        if k == "test":
            return {"stat": truth["stat"], "p": truth["p"]}
        return truth

    # -- wrong answers: the case's own trap if it has one, else a shifted value -----
    def _wrong(self, case: Case, truth: Any, b: str, request: AnswerRequest) -> Any:
        if b == "wrong_random":
            rng = random.Random(f"{case.id}:{request.seed}")
            return rng.uniform(-1e6, 1e6)
        if case.traps is not None:
            return case.traps(case.frames())[0]
        return _shift(self._right(case, truth)) if not case.must_flag else 12345.0

    @staticmethod
    def _jitter(case: Case, value: Any, seed: int) -> Any:
        """Correct within tolerance, but a different number every run.

        The offset is 40% of the case's own tolerance (scaled 1/3..3/3 by the
        run), so it never leaves the accepted band and is large enough to change
        the canonical string at the case's declared decimals.
        """
        scale = 0.4 * (1 + seed % 3) / 3

        def nudge(x: Any, tol: Tol) -> Any:
            n = _num(x)
            if n is None or isinstance(x, bool) or case.kind in ("int", "set", "label"):
                return x
            width = max(tol.abs, tol.rel * abs(n))
            return n + scale * width if width > 0 else n
        if isinstance(value, dict):
            return {k: nudge(v, _tol_for(case.tol, k)) for k, v in value.items()}
        return nudge(value, _tol_for(case.tol, ""))


def _shift(value: Any) -> Any:
    if isinstance(value, dict):
        return {k: _shift(v) for k, v in value.items()}
    if isinstance(value, list):
        return list(value) + ["__extra__"]
    n = _num(value)
    if isinstance(value, str) or n is None:
        return str(value) + "_wrong"
    return n * 1.5 + 1.0
