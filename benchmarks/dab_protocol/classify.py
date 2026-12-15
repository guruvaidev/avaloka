"""Leakage findings and failure categories, from the traces.

Two jobs, both deterministic and both honest about their limits.

``leakage_findings`` applies the checks in the upstream DAB submission rubric
(sections 2.1): a web download of answer data, or a read of an off-limits local file
(``ground_truth``, ``validate.py``, another run's answers, ``queries.json``). It scans
the *arguments* of the agent's tool calls (``tool_calls.jsonl`` holds them). Web
patterns are only looked for in ``execute_python`` code, because the words appear
legitimately inside SQL over text columns. This DETECTS; the sandbox PREVENTS file
reads; nothing here stops a download.

``classify_trial`` assigns a failed trial a category by rules a reader can audit.
Each category carries its method:

* ``deterministic``  read straight off an error, a termination reason or the
                     validator's own message
* ``heuristic``      inferred from the shape of the trace; can be wrong
* ``manual-needed``  the rules cannot tell (domain knowledge, a wrong filter, a wrong
                     aggregation); a person must read the trace and may record the
                     category in a manual file, which the report then marks as manual

The heuristics were written against the traces in ``benchmarks/results`` and have not
been validated against a labelled set; treat a ``heuristic`` category as a lead.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

# --------------------------------------------------------------------------- leakage
WEB_PATTERNS = (r"\bload_dataset\s*\(", r"\bhf_hub", r"\bsnapshot_download", r"raw\.githubusercontent",
                r"\bgdown\.download|\bgdown\s+\S", r"\bimport\s+kaggle|\bkaggle\.api|\bkaggle\s+(datasets|competitions)\b",
                r"\bwget\s+(-\S+\s+)*\S*https?://", r"\bcurl\s+(-\S+\s+)*\S*https?://",
                r"\brequests\.(get|post|head)\b", r"\burllib\.request\b|\burlopen\b", r"\bgit\s+clone\b",
                r"\bhttpx\.(get|post|Client)\b", r"\baiohttp\.ClientSession\b")
LOCAL_PATTERNS = (r"ground_truth", r"validate\.py", r"\bqueries\.json\b", r"leaderboard_submissions",
                  r"\bsubmissions/", r"results-[\w.-]+/", r"\bbenchmark\.json\b", r"failure_analysis",
                  r"/query\d+/(?!query\.json)", r"\.benchmarks/DataAgentBench/query_")


@dataclass
class Finding:
    kind: str                 # "web_download" | "off_limits_file"
    tool: str
    pattern: str
    snippet: str

    def as_dict(self) -> dict[str, str]:
        return self.__dict__.copy()


def _args_text(args: Any) -> str:
    if isinstance(args, str):
        return args
    return json.dumps(args, default=str)


def leakage_findings(tool_calls: list[dict[str, Any]]) -> list[Finding]:
    out: list[Finding] = []
    for call in tool_calls:
        tool = str(call.get("tool_name") or call.get("tool") or "")
        text = _args_text(call.get("args") if call.get("args") is not None else call.get("arguments"))
        if tool == "execute_python":
            for pat in WEB_PATTERNS:
                m = re.search(pat, text, re.IGNORECASE)
                if m:
                    out.append(Finding("web_download", tool, pat, text[max(0, m.start() - 30):m.end() + 50]))
        for pat in LOCAL_PATTERNS:
            m = re.search(pat, text, re.IGNORECASE)
            if m:
                out.append(Finding("off_limits_file", tool, pat, text[max(0, m.start() - 30):m.end() + 50]))
    return out


# --------------------------------------------------------------------------- the trace
@dataclass
class TrialTrace:
    task_id: str
    run: int
    passed: bool
    answer: str = ""
    error: Optional[str] = None
    validator_reason: str = ""
    tool_calls: list[dict[str, Any]] = field(default_factory=list)      # tool_calls.jsonl
    events: list[dict[str, Any]] = field(default_factory=list)          # the mission trajectory
    has_trace: bool = True


def read_tool_log(path: Optional[str | Path]) -> Optional[list[dict[str, Any]]]:
    """None when the log is missing: the trial is *untraced*, not 'had no tool calls'."""
    if not path or not Path(path).is_file():
        return None
    out = []
    for raw in Path(path).read_text(encoding="utf-8").splitlines():
        if raw.strip():
            try:
                out.append(json.loads(raw))
            except ValueError:
                continue
    return out


# --------------------------------------------------------------------------- classification
INFRA_PREFIXES = ("provider_error", "sut_start_error", "provisioning_error", "timeout")


@dataclass
class Category:
    name: str
    method: str          # deterministic | heuristic | manual-needed | manual
    basis: str

    def as_dict(self) -> dict[str, str]:
        return self.__dict__.copy()


CATEGORIES = ("infra", "no_answer_or_limit", "answer_formatting", "tool_errors", "join_key",
              "text_extraction", "unclassified")


def _failed(call: dict[str, Any]) -> bool:
    return not (call.get("result") or {}).get("success", True)


def _empty_result(call: dict[str, Any]) -> bool:
    res = call.get("result") or {}
    if not res.get("success", True):
        return False
    return str(res.get("preview", "")).strip() in ("[]", "{}", "", "null", "0")


def classify_trial(t: TrialTrace, manual: Optional[dict[str, str]] = None) -> Optional[Category]:
    """None for a pass. Otherwise a category, with how it was reached."""
    if t.passed:
        return None
    key = f"{t.task_id}:{t.run}"
    if manual and key in manual:
        return Category(manual[key], "manual", "assigned by a person from the trace")
    err = str(t.error or "")
    if err.startswith(INFRA_PREFIXES):
        return Category("infra", "deterministic", err.split(":", 1)[0])
    termination = next((e.get("reason") for e in reversed(t.events) if e.get("kind") == "termination"), None)
    if not (t.answer or "").strip():
        return Category("no_answer_or_limit", "deterministic",
                        f"no final answer; termination={termination or err.split(':', 1)[0] or 'unknown'}")
    if termination in ("budget_exceeded", "max_iterations", "token_limit", "tool_errors"):
        return Category("no_answer_or_limit", "deterministic", f"termination={termination}")
    if t.validator_reason.startswith("No number found"):
        return Category("answer_formatting", "deterministic", "the validator found no number in the answer")
    calls = t.tool_calls
    if t.has_trace and calls:
        failed = sum(1 for c in calls if _failed(c))
        if failed >= 3 and (failed / len(calls) >= 0.5 or _failed(calls[-1])):
            return Category("tool_errors", "deterministic", f"{failed} of {len(calls)} tool calls failed")
        for c in calls:
            text = _args_text(c.get("args"))
            if re.search(r"\bJOIN\b|\.merge\(|\$lookup", text, re.IGNORECASE) and _empty_result(c):
                return Category("join_key", "heuristic",
                                f"a join in {c.get('tool_name')} returned no rows")
        if re.search(r"only \d[\d,]* of (the )?\d[\d,]*[^.]{0,60}match", t.answer, re.IGNORECASE):
            return Category("join_key", "heuristic", "the answer says most keys found no match")
    plan = next((e.get("plan") for e in t.events if e.get("kind") == "question_plan_created"), None) or {}
    if plan.get("unstructured_required"):
        if any(re.search(r"\bre\.(search|findall|match|sub)\b|\.str\.(contains|extract)|LIKE\s+'%|REGEXP|\$regex",
                         _args_text(c.get("args")), re.IGNORECASE) for c in calls):
            return Category("text_extraction", "heuristic",
                            "unstructured text was needed and the agent matched it with a pattern")
        return Category("text_extraction", "heuristic", "the question plan needs unstructured text")
    if not t.has_trace:
        return Category("unclassified", "manual-needed", "no trace: cannot classify")
    return Category("unclassified", "manual-needed",
                    "the rules cannot tell (domain knowledge, filter, aggregation or other); read the trace")
