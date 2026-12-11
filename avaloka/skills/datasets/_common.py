"""Shared helpers for the skill generators: a seeded RNG and a date index."""

from __future__ import annotations

import numpy as np
import pandas as pd


def rng(seed: int) -> np.random.Generator:
    return np.random.default_rng(seed)


def days(start: str, n: int) -> pd.DatetimeIndex:
    return pd.date_range(start, periods=n, freq="D")


def months(start: str, n: int) -> pd.DatetimeIndex:
    return pd.date_range(start, periods=n, freq="MS")


def close(a: float, b: float, *, rel: float = 0.0, abs_: float = 0.0) -> bool:
    """``a`` within ``rel`` of ``b`` relatively, or within ``abs_`` absolutely."""
    return abs(a - b) <= max(abs_, rel * abs(b))


class Dataset:
    """What a generator hands the schema's loader: named tables and the planted truth.

    The breadth generators return one frame (``generate``) and a module-level
    ``TRUTH``; :func:`as_dataset` adapts that pair to the ``fn(seed) -> .tables /
    .truth`` contract of the deep-skill schema without changing either.
    """

    def __init__(self, tables: dict, truth: dict) -> None:
        self.tables = tables
        self.truth = truth


def as_dataset(generate, truth: dict, *, table: str = "t"):
    def dataset(seed: int):
        return Dataset({table: generate(seed)}, dict(truth))
    dataset.__doc__ = f"``{table}`` from ``generate(seed)`` plus the module's TRUTH, as a Dataset."
    return dataset
