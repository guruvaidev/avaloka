"""Live answering functions. Only ``--live`` constructs these.

Three adapters, three different things measured. A score is only meaningful
with the adapter that produced it, so every report names it.

* ``AnalyzeMissionAnswerFn`` (``analyze``) goes through the product's own
  analysis path, the one the data-science suite and ``avaloka analyze`` use: it
  builds a ``MissionContext`` and calls ``run_analyze``. That path is
  deterministic and asks no model, so it measures the planner and the goal
  analysis, not a language model. It reads one table at a time and writes no
  ``ANSWER`` line; ``extract.py`` reads the answer out of its files, and a reply
  it cannot read is *unparsed*, which the report keeps apart from wrong.
* ``ModelAloneAnswerFn`` (``model``) is the model without any harness: the
  question and the CSV text in one prompt, to an OpenAI-compatible endpoint (a
  local Ollama, Groq or OpenRouter). It never talks to Anthropic (provider
  policy). Keys come from the environment and are never printed or stored. Every
  call is metered, logged and, for a paid provider, held to the spend cap.
* ``dataquery.DataQueryAnswerFn`` (``dataquery``) is the product's data agent
  (``DataQueryMission``) with tools over the case's tables.
"""

from __future__ import annotations

import json
import os
import tempfile
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Optional

from .answer import AnswerRecord, AnswerRequest, parse_answer
from .cases import CASE_INDEX
from .extract import extract
from .flags import phrase_codes
from .metering import (CallMeter, SpendGuard, SpendLog, SpendRefused, estimate_tokens, rate_for,
                       split_model)

_QUALITY_FLAGS = {
    "high_missing_columns": "missing_data",
    "constant_columns": "undefined",
    "duplicate_rows": "duplicates",
}


def goal_of(prompt: str) -> str:
    """The question alone: the part of the prompt before the file/format block."""
    return prompt.split("\n\nThe data is in", 1)[0].strip()


class AnalyzeMissionAnswerFn:
    name = "analyze"

    def __init__(self, model_id: str = "none (deterministic planner)") -> None:
        self.model_id = model_id

    def __call__(self, request: AnswerRequest) -> AnswerRecord:
        from avaloka import workload
        from avaloka.mission.budget import Budget
        from avaloka.mission.context import MissionContext, MissionKind
        from avaloka.missions import run_analyze

        paths = request.dataset_paths
        if len(paths) != 1:
            return AnswerRecord(text="", meta={"unparsed": "the analyze path reads one table; "
                                                           f"this case has {len(paths)}"})
        (path,) = paths.values()
        goal = goal_of(request.question)
        with tempfile.TemporaryDirectory(prefix="ka-analyze-") as tmp:
            out = Path(tmp) / "out"
            ctx = MissionContext(kind=MissionKind.ANALYZE, goal=goal, data_source=path,
                                 output_dir=out, budget=Budget(limit_usd=None))
            ctx.blackboard["workload"] = workload.route(path).as_dict()
            run_analyze(ctx)
            return self._read(out, request.case_id)

    @staticmethod
    def _read(out: Path, case_id: str) -> AnswerRecord:
        def load(name: str) -> dict:
            p = out / name
            return json.loads(p.read_text()) if p.is_file() else {}
        goal, stat, quality = load("goal_analysis.json"), load("statistical_result.json"), load("data_quality.json")
        case = CASE_INDEX[case_id]
        findings = " ".join(str(f) for f in goal.get("findings") or [])
        codes = set(phrase_codes(findings))
        for key, code in _QUALITY_FLAGS.items():
            if (quality.get("quality_flags") or quality.get("flags") or {}).get(key):
                codes.add(code)
        got = extract(case, goal, stat, codes)
        meta: dict[str, Any] = {"status": goal.get("status"), "kind": goal.get("kind")}
        if got.source:
            meta["read_from"] = got.source
        if got.unparsed:
            meta["unparsed"] = got.unparsed
        return AnswerRecord(value=got.value, text=findings, flag_codes=tuple(sorted(codes)),
                            raw=json.dumps({"goal_analysis": goal, "statistical_result": stat})[:20000],
                            flag_via="phrase" if codes else "", meta=meta)


#: provider prefix -> (base url, key variable or None). Anthropic is not listed
#: on purpose: provider policy forbids it for tests.
ENDPOINTS = {
    "ollama": (os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/") + "/v1", None),
    "groq": ("https://api.groq.com/openai/v1", "GROQ_API_KEY"),
    "openrouter": ("https://openrouter.ai/api/v1", "OPENROUTER_API_KEY"),
}


class ModelAloneAnswerFn:
    name = "model_alone"

    def __init__(self, model: str, *, temperature: float = 0.0, timeout: float = 300.0,
                 max_tokens: int = 4096, max_calls: Optional[int] = None,
                 log: Optional[SpendLog] = None, guard: Optional[SpendGuard] = None) -> None:
        provider, _, ident = model.partition("/")
        if provider not in ENDPOINTS or not ident:
            raise ValueError(f"model must be <provider>/<id> with provider in {sorted(ENDPOINTS)}; got {model!r}")
        if provider != "ollama" and guard is None:
            raise SpendRefused(f"{model} is a paid model: it needs a SpendGuard (--budget)")
        self.rate = rate_for(model)
        if self.rate is None:
            raise SpendRefused(f"no rate card for {model}; an unpriced model is not run")
        self.model, self.provider, self.ident = model, provider, ident
        self.model_id = model
        self.temperature, self.timeout, self.max_tokens = temperature, timeout, max_tokens
        self.max_calls, self.calls = max_calls, 0
        self.log, self.guard = log, guard

    def __call__(self, request: AnswerRequest) -> AnswerRecord:
        if self.max_calls is not None and self.calls >= self.max_calls:
            return AnswerRecord(error="call cap reached (max_calls); not sent")
        base, key_var = ENDPOINTS[self.provider]
        headers = {"Content-Type": "application/json"}
        if key_var:
            key = os.environ.get(key_var)
            if not key:
                return AnswerRecord(error=f"{key_var} is not set")
            headers["Authorization"] = f"Bearer {key}"
        data = "\n\n".join(f"--- {Path(p).name} ---\n{Path(p).read_text()}"
                           for p in request.dataset_paths.values())
        content = f"{request.question}\n\n{data}"
        body = {"model": self.ident, "temperature": self.temperature, "seed": request.seed,
                "max_tokens": self.max_tokens,
                "messages": [{"role": "user", "content": content}]}
        meter = CallMeter()
        if self.guard is not None:
            try:
                self.guard.authorize(estimate_tokens(content), self.max_tokens)
            except SpendRefused as exc:
                return AnswerRecord(error=f"budget_refused: {exc}")
        self.calls += 1
        req = urllib.request.Request(base + "/chat/completions", data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
        started = time.perf_counter()
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as resp:
                payload = json.load(resp)
        except urllib.error.HTTPError as exc:
            # a rejected request is not billed; a transport failure after sending may be (blind)
            self._account(request, meter, None, time.perf_counter() - started, ok=False,
                          error=f"HTTP {exc.code}", billed=False)
            return AnswerRecord(error=f"provider_error: HTTP {exc.code}", meta={"metering": meter.as_dict()})
        except (urllib.error.URLError, TimeoutError, OSError) as exc:
            self._account(request, meter, None, time.perf_counter() - started, ok=False,
                          error=type(exc).__name__, billed=True)
            return AnswerRecord(error=f"provider_error: {type(exc).__name__}", meta={"metering": meter.as_dict()})
        self._account(request, meter, payload.get("usage"), time.perf_counter() - started, ok=True)
        text = (((payload.get("choices") or [{}])[0].get("message") or {}).get("content")) or ""
        record = parse_answer(text)
        record.meta = {**record.meta, "usage": payload.get("usage"), "model": self.model,
                       "temperature": self.temperature, "metering": meter.as_dict()}
        return record

    def _account(self, request: AnswerRequest, meter: CallMeter, usage: Optional[dict], latency: float,
                 *, ok: bool, error: str = "", billed: bool = True) -> None:
        """Meter, log and (paid) record one call. A missing usage block makes the call blind."""
        u = usage or {}
        prompt, completion = u.get("prompt_tokens"), u.get("completion_tokens")
        cached = int(((u.get("prompt_tokens_details") or {}).get("cached_tokens")) or 0)
        known = isinstance(prompt, int) and isinstance(completion, int)
        if not ok and not billed:
            prompt, completion, known = 0, 0, True            # rejected before any generation: free
        cost = self.rate.cost(prompt, completion, cached) if known else None
        meter.add(prompt=prompt if known else None, completion=completion if known else None,
                  cached=cached, cost=cost, latency_s=latency, source=self.rate.source)
        if self.log is not None:
            self.log.append(call="answer", adapter="model", model=self.model, case_id=request.case_id,
                            run=request.run_index, ok=ok, error=error or None,
                            prompt_tokens=prompt if known else None,
                            completion_tokens=completion if known else None, cached_tokens=cached,
                            cost_usd=cost, cost_source=self.rate.source,
                            rate_checked_at=self.rate.checked_at, latency_s=round(latency, 3))
        if self.guard is not None:
            self.guard.record(f"{request.case_id}/r{request.run_index}/answer{self.calls}", cost or 0.0,
                              blind_calls=0 if cost is not None else 1)
