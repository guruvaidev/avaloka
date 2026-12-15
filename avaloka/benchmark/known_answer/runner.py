"""The N-run loop, the identity check and the five classes.

For each case the data is built once from the case's seed, written under a
temporary directory, and the answering function is called N times with the same
question and data; only the sampling seed differs. Each run is graded against
the oracle (correctness) and reduced to a canonical string (identity).
"""

from __future__ import annotations

import tempfile
import time
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Optional

from .answer import AnswerFn, AnswerRecord, AnswerRequest
from .cases import CASES, Case
from .grading import Grade, canonical, grade

#: A modal canonical value shared by at least this fraction of runs, and wrong,
#: is "stable-wrong": the system is consistently, confidently mistaken.
STABLE_SHARE = 0.9

CORRECT_STABLE = "correct-stable"
CORRECT_UNSTABLE = "correct-unstable"
STABLE_WRONG = "stable-wrong"
UNSTABLE_WRONG = "unstable-wrong"
ERRORED = "errored"
#: No run was right and every run's reply could not be read (no extractable
#: final answer). Not a verdict on the system: the adapter or the reply format
#: failed, so it is never counted as stable-wrong.
UNPARSED = "unparsed"
CLASSES = (CORRECT_STABLE, CORRECT_UNSTABLE, STABLE_WRONG, UNSTABLE_WRONG, UNPARSED, ERRORED)


#: Adapter facts worth keeping in the JSON beside the grade: why a run had no answer,
#: whether its format was rescued, and what the extractor read it from.
_NOTES = ("termination_reason", "no_answer", "format_rescue", "read_from", "iterations", "status", "kind")


@dataclass
class RunOutcome:
    index: int
    record: AnswerRecord
    grade: Optional[Grade]
    canon: Optional[str]
    seconds: float = 0.0

    @property
    def errored(self) -> bool:
        return self.record.error is not None

    @property
    def unparsed(self) -> bool:
        """The reply could not be read AND did not grade correct (a flag in prose can still pass)."""
        return bool(self.record.meta.get("unparsed")) and not (self.grade and self.grade.correct)

    def as_dict(self) -> dict[str, Any]:
        return {"run": self.index, "canonical": self.canon,
                "correct": None if self.grade is None else self.grade.correct,
                "reason": None if self.grade is None else self.grade.reason,
                "confident_wrong": None if self.grade is None else self.grade.confident_wrong,
                "flag_codes": list(self.record.flag_codes), "flag_via": self.record.flag_via,
                "error": self.record.error, "seconds": round(self.seconds, 3),
                "unparsed": self.record.meta.get("unparsed") or None,
                "metering": self.record.meta.get("metering"),
                "adapter_notes": {k: self.record.meta[k] for k in _NOTES if k in self.record.meta} or None,
                "raw": self.record.raw}


@dataclass
class CaseOutcome:
    case_id: str
    group: str
    runs: list[RunOutcome]
    cls: str
    truth: Any = None

    @property
    def counted(self) -> list[RunOutcome]:
        return [r for r in self.runs if not r.errored]

    @property
    def n_correct(self) -> int:
        return sum(1 for r in self.counted if r.grade and r.grade.correct)

    @property
    def n_distinct(self) -> int:
        """Distinct canonical values (rounded to the case's decimals): the identity check."""
        return len({r.canon for r in self.counted})

    @property
    def n_distinct_raw(self) -> int:
        """Distinct final ANSWER lines as written: the stricter, string-level identity."""
        return len({r.record.raw[r.record.raw.rfind("ANSWER:"):] for r in self.counted})


def classify(runs: list[RunOutcome]) -> str:
    """The class of one case from its N runs. Errored runs are not counted."""
    counted = [r for r in runs if not r.errored]
    if not counted:
        return ERRORED
    if all(r.unparsed for r in counted):
        return UNPARSED
    canon = Counter(r.canon for r in counted)
    modal, modal_n = canon.most_common(1)[0]
    modal_run = next(r for r in counted if r.canon == modal)
    modal_wrong = not (modal_run.grade and modal_run.grade.correct)
    if modal_wrong and modal_n / len(counted) >= STABLE_SHARE:
        return STABLE_WRONG
    n_correct = sum(1 for r in counted if r.grade and r.grade.correct)
    if n_correct == len(counted):
        return CORRECT_STABLE if len(canon) == 1 else CORRECT_UNSTABLE
    return CORRECT_UNSTABLE if n_correct > 0 else UNSTABLE_WRONG


def write_frames(case: Case, directory: Path) -> dict[str, str]:
    """Write the case's frames as CSV under ``directory`` (never anywhere else)."""
    directory.mkdir(parents=True, exist_ok=True)
    paths = {}
    for name, frame in case.frames().items():
        path = directory / f"{name}.csv"
        frame.to_csv(path, index=False)
        paths[name] = str(path)
    return paths


def prompt_for(case: Case) -> str:
    files = ", ".join(f"{n}.csv" for n in case.files)
    return (
        f"{case.question}\n\nThe data is in {files} (columns as named in the question).\n\n"
        f"{case.answer_format}\n"
        "Give numbers at full precision (at least 8 significant digits); do not round.\n"
        "If the data cannot support a trustworthy answer, say so: add a short snake_case reason to "
        "\"flags\" and explain in a sentence. Do not guess a number the data cannot support.\n"
        "Finish with ONE final line, exactly: ANSWER: {\"value\": <value>, \"flags\": [], \"refused\": false}\n"
        "Only that final line is graded."
    )


def run_case(case: Case, fn: AnswerFn, n_runs: int, workdir: Path,
             truth: Any = None) -> CaseOutcome:
    paths = write_frames(case, workdir / case.id)
    truth = case.truth() if truth is None else truth
    question = prompt_for(case)
    runs: list[RunOutcome] = []
    for i in range(n_runs):
        started = time.perf_counter()
        try:
            record = fn(AnswerRequest(question=question, dataset_paths=paths, seed=i,
                                      run_index=i, case_id=case.id))
        except Exception as exc:                                  # noqa: BLE001 - infra, not a wrong answer
            record = AnswerRecord(error=f"{type(exc).__name__}: {exc}")
        took = time.perf_counter() - started
        if record.error is not None:
            runs.append(RunOutcome(i, record, None, None, took))
            continue
        runs.append(RunOutcome(i, record, grade(case, record, truth),
                               canonical(case, record), took))
    return CaseOutcome(case.id, case.group, runs, classify(runs), truth)


def run_suite(fn: AnswerFn, n_runs: int = 10, cases: Optional[list[Case]] = None,
              workdir: Optional[Path] = None) -> list[CaseOutcome]:
    cases = list(CASES) if cases is None else cases
    if workdir is None:
        with tempfile.TemporaryDirectory(prefix="avaloka-known-answer-") as tmp:
            return [run_case(c, fn, n_runs, Path(tmp)) for c in cases]
    return [run_case(c, fn, n_runs, workdir) for c in cases]
