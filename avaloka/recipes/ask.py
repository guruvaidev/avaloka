"""Ask one question of one file: the entry point Instant Analysis calls.

``answer`` loads the file under a budget, picks a recipe from the question and
runs it. The recipe is chosen by the deterministic heuristics first; a model is
consulted only when they are unsure (low confidence, an ambiguous tie) and
only through an :class:`~avaloka.recipes.intent_model.IntentClient` the caller
supplies. The model sees the question, column names and column roles — never a
row — and every figure in the answer is still written by code.

Nothing here imports ``app.*`` (S1.08).
"""

from __future__ import annotations

import dataclasses
import logging
import os
import threading
from pathlib import Path
from typing import Mapping

from avaloka.outcomes import semantics as _sem

from . import library as _library  # noqa: F401  (importing registers the recipes)
from .base import Intent, Refusal, RunResult, Verdict
from .budget import Budget, from_env
from .engine import (RecipesDependencyError, SourceTooLarge, connect, interrupted, out_of_memory, query,
                     readable, register, timed)
from .intent import cue_scores, heuristic_intent
from .intent_model import IntentClient, model_intent
from .registry import get
from .run import _refused, build_profile, run
from .specs import SPECS

log = logging.getLogger(__name__)

#: At or above this the heuristic intent is used without asking a model.
CONFIDENT = 0.8
#: A tie-break offers the model at most this many recipes (design §3.1).
MAX_CANDIDATES = 3

NOT_ONE_QUESTION = Refusal(
    "unsupported_question",
    "This looks like more than one question. Ask one question about one thing, and ask the next separately.")
NOT_RECOGNISED = Refusal(
    "unsupported_question",
    "This question does not match one of the analyses that can be checked automatically "
    "(profile, describe, trend, compare periods, segment, retention, correlate, drivers, anomalies, A/B test). "
    "Try naming a column and what to do with it, for example: how does revenue trend by month?")


def _refusal_result(refusal: Refusal) -> RunResult:
    # A refusal before any recipe is chosen is carried on the profile recipe's id;
    # the caller reads `refusal`, not the recipe.
    return RunResult("profile", SPECS["profile"].version, Verdict.REFUSE, reason=refusal.reason, refusal=refusal)


#: One attempt at the model, then the rules; seconds. Its own deadline, outside the run's wall clock.
INTENT_TIMEOUT_ENV = "AVALOKA_INSTANT_INTENT_TIMEOUT_S"
INTENT_TIMEOUT_DEFAULT_S = 8.0


def intent_timeout_s() -> float:
    try:
        value = float(os.environ.get(INTENT_TIMEOUT_ENV, INTENT_TIMEOUT_DEFAULT_S))
    except ValueError:
        return INTENT_TIMEOUT_DEFAULT_S
    return value if value > 0 else INTENT_TIMEOUT_DEFAULT_S


class _Deadline:
    """An IntentClient that gives its model one attempt of at most ``seconds``; a stalled call
    yields None (so the rules decide) and is left to finish on a daemon thread."""

    def __init__(self, client: IntentClient, seconds: float) -> None:
        self._client, self._seconds = client, seconds

    def complete(self, system: str, prompt: str, *, max_tokens: int = 300) -> str | None:
        box: list[str | None] = []
        worker = threading.Thread(target=lambda: box.append(self._client.complete(system, prompt, max_tokens=max_tokens)),
                                  daemon=True)
        worker.start()
        worker.join(self._seconds)
        if worker.is_alive():
            log.warning("intent model gave no answer in %.1f s; using the heuristic intent", self._seconds)
            return None
        return box[0] if box else None


def choose_intent(question: str, sem: Mapping[str, _sem.ColumnSemantics], profile: Mapping[str, object],
                  client: IntentClient | None, timeout_s: float | None = None) -> Intent:
    """Heuristics first; the model only when they are unsure, and only if it returns something valid."""
    intent = heuristic_intent(question, sem, profile)  # type: ignore[arg-type]
    if client is None or (intent.recipe is not None and intent.confidence >= CONFIDENT):
        return intent
    scores = cue_scores(question)
    if not scores:
        # No rule cued any analysis. A small model still picks one ("a poem about the sea" came back
        # as an answered data profile), so it only breaks ties among cued recipes: no cue, no model.
        return intent
    ranked = sorted(scores, key=lambda r: -scores[r])[:MAX_CANDIDATES]
    candidates = [SPECS[r] for r in ranked]
    try:
        modelled = model_intent(_Deadline(client, timeout_s if timeout_s is not None else intent_timeout_s()),
                                question, sem, candidates)
    except Exception:  # a model that is down must not take the analysis with it
        log.warning("intent model failed; using the heuristic intent", exc_info=True)
        return intent
    if modelled is None or modelled.recipe is None:
        return intent
    flags = tuple(dict.fromkeys(modelled.flags + intent.flags))
    return dataclasses.replace(modelled, flags=flags)


def answer(source: str | Path, question: str, *, clarify: Mapping[str, str] | None = None,
           client: IntentClient | None = None, budget: Budget | None = None,
           intent_timeout: float | None = None) -> tuple[RunResult, Intent | None]:
    """:func:`_answer`, with a CSV that is not UTF-8 transcoded for the length of the run."""
    with readable(source) as data:
        return _answer(data, source, question, clarify=clarify, client=client, budget=budget,
                       intent_timeout=intent_timeout)


def _answer(data: str | Path, source: str | Path, question: str, *, clarify: Mapping[str, str] | None = None,
           client: IntentClient | None = None, budget: Budget | None = None,
           intent_timeout: float | None = None) -> tuple[RunResult, Intent | None]:
    """Run one question over ``source``; returns the result and the intent used (None before one exists).

    ``clarify`` is the user's answer to an earlier ``ask``: ``{"parameter", "option"}``.
    """
    budget = budget or from_env()
    try:
        con = connect(data, budget=budget)
    except RecipesDependencyError as exc:
        return _refusal_result(Refusal("missing_dependency", str(exc))), None
    with timed(con, budget.wall_clock_s):
        try:
            info = register(con, data, budget)
            df = query(con, "SELECT * FROM t")
        except SourceTooLarge:
            return _refusal_result(Refusal("too_large", "This file is too large to analyse in one question.")), None
        except Exception as exc:
            if interrupted(exc):
                return _refusal_result(Refusal("engine_timeout", "Reading this file took too long.")), None
            if out_of_memory(exc):
                return _refusal_result(Refusal("too_large", "This file is too large to analyse in one question.")), None
            raise
        sem = _sem.infer(df)
        profile = build_profile(df, source=str(source), total_rows=info.total_rows)
    # The model (if asked at all) has its own short deadline and is outside the analysis's wall clock.
    intent = choose_intent(question, sem, profile, client, intent_timeout)
    if "multi_question" in intent.flags:
        return _refusal_result(NOT_ONE_QUESTION), intent
    if intent.recipe is None:
        return _refusal_result(NOT_RECOGNISED), intent
    if clarify:
        param = clarify.get("parameter")
        option = clarify.get("option")
        if param and option:
            intent = dataclasses.replace(intent, params={**intent.params, param: option})
    with timed(con, budget.wall_clock_s) as clock:
        recipe = get(intent.recipe)
        try:
            result = run(recipe, intent, con, sem, profile, budget=budget, source_info=info, clock=clock)
        except Exception as exc:  # a clarify answer that names a column the file lacks, say
            log.warning("recipe %s did not run: %s", intent.recipe, exc, exc_info=True)
            return _refused(recipe, "internal"), intent
        return result, intent
