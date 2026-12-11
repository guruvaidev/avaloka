"""A minimal valid SKILL.md, used by the recognizer tests as the thing to break."""

from __future__ import annotations

import copy
from typing import Any

import yaml

FRONT: dict[str, Any] = {
    "name": "sample",
    "version": "1.0",
    "status": "planned",
    "description": "A one-line description",
    "domain": "general",
    "level": "statistics",
    "editions": ["oss", "professional"],
    "roles": {
        "required": [{"role": "timestamp"}, {"role": "amount", "hints": ["total"]}],
        "optional": [{"role": "category"}],
    },
    "steps": [
        {"id": "s1", "uses": "recipe:profile", "lane": "base"},
        {"id": "s2", "uses": "recipe:trend", "params": {"measure": "$amount", "time": "$timestamp"},
         "lane": "base", "after": ["s1"]},
        {"id": "s3", "uses": "primitive:robust_z", "params": {"measures": ["$amount"]}, "lane": "score",
         "after": ["s1"]},
        {"id": "s4", "uses": "sql:by_cat", "query": "SELECT {category}, sum({amount}) FROM t GROUP BY 1",
         "lane": "score", "after": ["s1"]},
    ],
    "checks": ["min_rows", "duplicates"],
    "outputs": ["table", "metric"],
    "swarm": {"lanes": ["base", "score"], "min_lanes": 1, "essential": ["base"], "merge": "worst_verdict"},
    "dataset": {
        "generator": "avaloka.skills.datasets.sample:generate",
        "seed": 7,
        "planted_truth": [{"id": "peak_month", "kind": "value", "description": "the planted peak"}],
        "public": [{"name": "X", "url": "https://example.org/x", "spdx": "CC-BY-4.0", "attribution": "X et al."}],
    },
    "questions": ["q one?", "q two?", "q three?"],
    "references": ["Topic A", "Topic B"],
}

BODY = """
## Use when
Text.

## Clarify first
Text.

## Method
Text.

## Statistical guards
Text.

## Report
Text.
"""


def render(front: dict[str, Any] | None = None, body: str = BODY) -> str:
    fm = yaml.safe_dump(FRONT if front is None else front, sort_keys=False)
    return f"---\n{fm}---\n{body}"


def mutated(**changes: Any) -> dict[str, Any]:
    """A deep copy of FRONT with top-level keys replaced (None removes a key)."""
    fm = copy.deepcopy(FRONT)
    for k, v in changes.items():
        if v is None:
            fm.pop(k, None)
        else:
            fm[k] = v
    return fm
