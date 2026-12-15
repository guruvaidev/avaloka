"""A deterministic stratified subset for a cheap first stage.

About twelve queries, at least one from every dataset, chosen with a fixed seed so
two operators get the same list. It reads only the task ids (``dab:<dataset>:<n>``),
never a question, an answer or a validator.

Strata are datasets. With a size above the dataset count, the extra slots go to the
datasets with the most queries (largest remainder), still seeded.
"""

from __future__ import annotations

import json
import random
from collections import defaultdict
from pathlib import Path
from typing import Iterable

DEFAULT_SIZE = 12
DEFAULT_SEED = 20261206


def select_subset(task_ids: Iterable[str], size: int = DEFAULT_SIZE,
                  seed: int = DEFAULT_SEED) -> list[str]:
    by_dataset: dict[str, list[str]] = defaultdict(list)
    for tid in sorted(set(task_ids)):
        prefix, dataset, query = tid.split(":", 2)
        if prefix != "dab":
            raise ValueError(f"not a DAB task id: {tid!r}")
        by_dataset[dataset].append(tid)
    datasets = sorted(by_dataset)
    if size < len(datasets):
        raise ValueError(f"size {size} is smaller than the {len(datasets)} datasets: "
                         "a stratified subset needs one query per dataset")
    rng = random.Random(seed)
    for d in datasets:
        by_dataset[d].sort(key=lambda t: int(t.rsplit(":", 1)[1]))
    chosen: dict[str, list[str]] = {}
    for d in datasets:
        pool = list(by_dataset[d])
        pick = rng.choice(pool)
        chosen[d] = [pick]
    extra = size - len(datasets)
    # largest remainder: datasets with more queries get the next slots
    order = sorted(datasets, key=lambda d: (-len(by_dataset[d]), d))
    while extra > 0:
        progressed = False
        for d in order:
            if extra == 0:
                break
            rest = [t for t in by_dataset[d] if t not in chosen[d]]
            if rest:
                chosen[d].append(rng.choice(rest))
                extra -= 1
                progressed = True
        if not progressed:
            break
    out = [t for d in datasets for t in sorted(chosen[d], key=lambda t: int(t.rsplit(":", 1)[1]))]
    return out


def subset_from_record(path: Path) -> list[str]:
    """The task ids of an earlier run, so a local cell can reuse exactly that list."""
    record = json.loads(Path(path).read_text())
    ids: list[str] = []
    for block in record.get("results", {}).values():
        ids.extend(block.get("tasks", {}).keys())
    return sorted(set(ids), key=lambda t: (t.split(":")[1], int(t.rsplit(":", 1)[1])))
