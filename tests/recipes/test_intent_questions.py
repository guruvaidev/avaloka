"""The rules-only router on questions harder than the goldens.

The number that matters most is how often the wrong analysis would run: a
question that is turned away or asked about costs the user a retry, a wrong
one that runs looks like an answer. The floors are the measured values; raise
them when the router improves. See ``intent_questions/README.md``.
"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from avaloka.outcomes.semantics import ColumnSemantics
from avaloka.recipes.base import Bound
from avaloka.recipes.intent import bind, heuristic_intent
from avaloka.recipes.specs import SPECS

QUESTIONS = Path(__file__).parent / "intent_questions"
#: set -> (fewest right, most wrong analyses that run)
FLOORS = {"dev": (103, 2), "heldout": (73, 6)}


def score(items: list[dict]) -> tuple[int, int]:
    right = wrong = 0
    for it in items:
        sem = {n: ColumnSemantics(name=n, role=r) for n, r in it["columns"].items()}
        expected = it["expected"]
        accepted = {expected["recipe"], *expected.get("also_accept", [])}
        intent = heuristic_intent(it["question"], sem, {})
        two = "multi_question" in intent.flags
        got = None if (intent.recipe is None or two) else intent.recipe
        if got in accepted or (two and it["category"] == "two_requests"):
            right += 1
        elif got is not None and isinstance(bind(intent, SPECS[got], sem, {}), Bound):
            wrong += 1
    return right, wrong


@pytest.mark.parametrize("name", sorted(FLOORS))
def test_router_on_harder_questions(name, capsys):
    items = json.loads((QUESTIONS / f"{name}.json").read_text())
    right, wrong = score(items)
    least_right, most_wrong = FLOORS[name]
    with capsys.disabled():
        print(f"\n  {name:8} right {right}/{len(items)}  wrong analysis run {wrong}")
    assert right >= least_right, f"{name}: {right} right, floor {least_right}"
    assert wrong <= most_wrong, f"{name}: {wrong} wrong analyses run, ceiling {most_wrong}"
