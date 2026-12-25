"""The ``dataquery`` adapter: the product's data agent answers a case's question.

This is the closest the suite gets to the product as a user meets it: the same
``avaloka.data_agent.DataQueryMission`` loop the DataAgentBench harness drives
(``scripts/avaloka_dab_agent.py``), the same model provider class, the same
stopping rules, the same ``return_answer`` finish. What differs is the world it
is given. DAB hands the agent databases and the sanctioned DAB tools; here the
case's tables are written as CSV files, loaded into a read-only SQLite file, and
the agent gets three read-only tools over them:

* ``list_tables``    names, columns, types and row counts
* ``query_sql``      one SELECT over the tables (SQLite dialect)
* ``execute_python`` pandas / numpy / scipy / statsmodels over the CSVs, in a
  subprocess with no provider keys in its environment

The final answer is the ``answer`` of ``return_answer``. The suite grades only the
``ANSWER: {...}`` line, so the question carries the format (see ``prompt_for``)
and the system description repeats it. If the agent returns an answer with no such
line, it is wrapped: an answer that is just the value ("49.28", "g2") by a pure
string step, anything longer by ONE bounded formatting call that turns the agent's
own words into the line (the DAB harness leaves answer shaping to its validator;
this is the suite's validator-side step). Either is named in the run's meta as
``format_rescue``; the formatting call is metered and sees no data, so it cannot
compute anything. A reply still unreadable after it is
*unparsed*, counted apart from wrong.

Every model call of the mission and of that formatting step goes through
``MeteredProvider``: tokens, cost, latency, the spend log and the cap.
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import sqlite3
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any, Callable, Optional

from avaloka.data_agent import (DataMissionRequest, DataQueryMission, MissionLimits,
                                MissionPolicy, ModelResponse, ModelUsage, PricingPolicy,
                                ProviderError, SourceSchema, TableSchema, ToolObservation,
                                profile_frames)
from avaloka.data_agent.contracts import ToolRegistry
from avaloka.data_agent.mission import PROMPT_VERSION

from .answer import AnswerRecord, AnswerRequest, parse_answer
from .flags import quality_flag_codes
from .metering import (CallMeter, LOCAL, SpendGuard, SpendLog, SpendRefused, Rate,
                       estimate_tokens, rate_for, split_model)

REPO_ROOT = Path(__file__).resolve().parents[3]
MAX_OUTPUT_BYTES = 20_000
SQL_ROW_LIMIT = 200

#: Error kinds that are the product failing to answer (a verdict). Anything else
#: from the mission (provider_error, a refused call) is infrastructure and excluded.
_NO_ANSWER_KINDS = {"budget_exceeded", "tool_error", "answer_error", "pricing_unconfigured"}

SYSTEM_DESCRIPTION = """
SOURCES: the tables of one analysis question, written as CSV files in the working
directory and loaded as SQL tables named after the files (without ".csv").
Use list_tables first to see them.

TOOLS:
- list_tables: table names, columns, types and row counts.
- query_sql: ONE read-only SELECT (SQLite dialect). Aggregate in SQL where you can.
- execute_python: Python 3 with pandas, numpy, scipy and statsmodels. Read the CSVs
  from the working directory (pd.read_csv("<table>.csv")). End the code with:
      print("__RESULT__:")
      print(json.dumps(<plain values>))
  (import json yourself; convert numpy values with float()/int()).

ANSWER FORMAT: call return_answer once. Its "answer" must END with ONE final line
exactly of the form
    ANSWER: {"value": <value>, "flags": [], "refused": false}
using the answer value described in the question. Give numbers at full precision.
If the data cannot support a trustworthy answer, say why in a sentence and put a
short snake_case reason in "flags" instead of guessing a number.
""".strip()

_FORMAT_PROMPT = (
    "Below is a data analyst's final reply and the answer format it was asked to use. "
    "Rewrite the reply's conclusion as ONE line, exactly: "
    'ANSWER: {"value": <value>, "flags": [], "refused": false}. '
    "Use only figures that appear in the reply; invent nothing, compute nothing. "
    "If the reply gives no answer or says the data cannot support one, use "
    '"value": null and put a short snake_case reason in "flags". Output only that line.'
)


# --------------------------------------------------------------------------- schema
def source_schema(tables: dict[str, Any]) -> SourceSchema:
    """The case's own schema, read from the frames the tools serve: EVERY table, and for
    each EVERY column, its row count and distinct counts. The review gate treats a refusal
    that names something absent from this schema as grounded, so it must never be partial:
    a column left out here would make a refusal about a real column look true."""
    return SourceSchema({
        name: TableSchema(tuple(str(c) for c in frame.columns), rows=int(len(frame)),
                          distinct={str(c): int(frame[c].nunique(dropna=True)) for c in frame.columns})
        for name, frame in tables.items()})


# --------------------------------------------------------------------------- tools
class CaseToolRegistry(ToolRegistry):
    """Read-only tools over one case's CSV tables."""

    def __init__(self, dataset_paths: dict[str, str], work_dir: Path, *, python_timeout_s: int = 60) -> None:
        import pandas as pd
        self.dir = work_dir
        self.dir.mkdir(parents=True, exist_ok=True)
        self.python_timeout_s = python_timeout_s
        self.tables: dict[str, Any] = {}
        db = self.dir / "case.sqlite"
        con = sqlite3.connect(db)
        for name, src in dataset_paths.items():
            frame = pd.read_csv(src)
            frame.to_csv(self.dir / f"{name}.csv", index=False)
            frame.to_sql(name, con, index=False)
            self.tables[name] = frame
        con.commit()
        con.close()
        self.db = db

    def specs(self) -> list[dict[str, Any]]:
        def fn(name: str, description: str, props: dict, required: list[str]) -> dict:
            return {"type": "function", "function": {
                "name": name, "description": description,
                "parameters": {"type": "object", "properties": props, "required": required}}}
        return [
            fn("list_tables", "List the tables with columns, types and row counts.", {}, []),
            fn("query_sql", "Run one read-only SELECT (SQLite) over the tables.",
               {"sql": {"type": "string"}}, ["sql"]),
            fn("execute_python", "Run Python (pandas, numpy, scipy, statsmodels) over the CSV files. "
               "Print '__RESULT__:' then a JSON string.", {"code": {"type": "string"}}, ["code"]),
        ]

    def execute(self, name: str, arguments: dict[str, Any], *, call_id: str) -> ToolObservation:
        try:
            if name == "list_tables":
                out = {t: {"rows": len(f), "columns": {c: str(f[c].dtype) for c in f.columns}}
                       for t, f in self.tables.items()}
                return self._ok(out, call_id, rows=len(out))
            if name == "query_sql":
                sql = str(arguments.get("sql") or "").strip().rstrip(";")
                if not re.match(r"(?is)^\s*(select|with)\b", sql) or ";" in sql:
                    return ToolObservation(False, "query_sql takes exactly one SELECT statement")
                # the mission runs tools on worker threads, so each query opens its own
                # connection, and that connection cannot write
                con = sqlite3.connect(f"file:{self.db}?mode=ro", uri=True)
                try:
                    con.execute("PRAGMA query_only = ON")
                    cur = con.execute(sql)
                    cols = [d[0] for d in cur.description or []]
                    rows = cur.fetchmany(SQL_ROW_LIMIT + 1)
                finally:
                    con.close()
                more = len(rows) > SQL_ROW_LIMIT
                rows = rows[:SQL_ROW_LIMIT]
                payload = {"columns": cols, "rows": [list(r) for r in rows], "truncated": more}
                return self._ok(payload, call_id, rows=len(rows))
            if name == "execute_python":
                return self._python(str(arguments.get("code") or ""), call_id)
            return ToolObservation(False, f"unknown tool: {name}")
        except Exception as exc:                                   # noqa: BLE001 - a tool error is data for the agent
            return ToolObservation(False, f"{type(exc).__name__}: {exc}"[:2000])

    def _ok(self, value: Any, call_id: str, rows: Optional[int] = None) -> ToolObservation:
        text = json.dumps(value, default=str, ensure_ascii=False)
        return ToolObservation(True, f"result_key=var_{call_id}; result={text[:MAX_OUTPUT_BYTES]}",
                               result_key=f"var_{call_id}", rows_read=rows, bytes_read=len(text))

    def _python(self, code: str, call_id: str) -> ToolObservation:
        # No provider keys, no inherited environment: the code sees the CSVs and nothing else.
        env = {"PATH": os.environ.get("PATH", ""), "PYTHONHASHSEED": "0", "HOME": str(self.dir)}
        try:
            proc = subprocess.run([sys.executable, "-I", "-c", code], cwd=self.dir, env=env,
                                  capture_output=True, text=True, timeout=self.python_timeout_s)
        except subprocess.TimeoutExpired:
            return ToolObservation(False, f"execute_python timed out after {self.python_timeout_s}s")
        if proc.returncode:
            return ToolObservation(False, (proc.stderr or "non-zero exit")[-2000:])
        out = proc.stdout
        marker = out.rfind("__RESULT__:")
        if marker < 0:
            return ToolObservation(False, "no __RESULT__: marker in the output; print it, then the JSON")
        result = out[marker + len("__RESULT__:"):].strip()
        return ToolObservation(True, f"result_key=var_{call_id}; result={result[:MAX_OUTPUT_BYTES]}",
                               result_key=f"var_{call_id}", bytes_read=len(result))

    def close(self) -> None:
        pass


# --------------------------------------------------------------------------- metered provider
class MeteredProvider:
    """Wraps a ``ModelProvider``: meter, log and guard every call."""

    def __init__(self, inner: Any, model: str, meter: CallMeter, *, log: Optional[SpendLog],
                 guard: Optional[SpendGuard], rate: Rate, context: dict[str, Any],
                 max_output_tokens: int, kind: str = "agent_step") -> None:
        self.inner, self.model, self.meter, self.log, self.guard = inner, model, meter, log, guard
        self.rate, self.context, self.max_output_tokens, self.kind = rate, context, max_output_tokens, kind
        self.refused: Optional[str] = None
        self.n = 0

    def complete(self, messages: list[dict[str, Any]], tools: list[dict[str, Any]], *,
                 timeout_s: float) -> ModelResponse:
        self.n += 1
        if self.guard is not None:
            try:
                self.guard.authorize(estimate_tokens(json.dumps(messages, default=str)),
                                     self.max_output_tokens)
            except SpendRefused as exc:
                self.refused = str(exc)
                raise ProviderError(f"budget_refused: {exc}") from exc
        started = time.perf_counter()
        try:
            resp = self.inner.complete(messages, tools, timeout_s=timeout_s)
        except Exception as exc:
            # a call that failed after being sent may still have been billed: it is blind, not free
            self._account(None, None, 0, time.perf_counter() - started, ok=False, error=type(exc).__name__)
            raise
        u: ModelUsage = resp.usage
        have = bool(u.prompt_tokens or u.completion_tokens)
        self._account(u.prompt_tokens if have else None, u.completion_tokens if have else None,
                      u.cached_prompt_tokens, time.perf_counter() - started, ok=True)
        return resp

    def _account(self, prompt: Optional[int], completion: Optional[int], cached: int,
                 latency: float, *, ok: bool, error: str = "") -> None:
        paid = self.guard is not None
        cost = None if prompt is None or completion is None else self.rate.cost(prompt, completion, cached)
        if not paid and prompt is None:
            cost = None                              # a local call without usage: tokens unknown, not zero
        self.meter.add(prompt=prompt, completion=completion, cached=cached, cost=cost,
                       latency_s=latency, source=self.rate.source)
        if self.log is not None:
            self.log.append(call=self.kind, n=self.n, model=self.model, ok=ok, error=error or None,
                            prompt_tokens=prompt, completion_tokens=completion, cached_tokens=cached,
                            cost_usd=cost, cost_source=self.rate.source,
                            rate_checked_at=self.rate.checked_at, latency_s=round(latency, 3),
                            **self.context)
        if self.guard is not None:
            # an unpriced or failed call is recorded at its upper bound's absence: 0 USD and one blind call
            self.guard.record(f"{self.context.get('case_id')}/r{self.context.get('run')}/{self.kind}{self.n}",
                              cost or 0.0, blind_calls=0 if cost is not None else 1)


_BARE = re.compile(r"^[\w.+\-|:/ ]{1,60}$")


def bare_answer(text: str) -> Optional[AnswerRecord]:
    """An answer that IS the value ("49.28", "[1, 2]", "g2"), wrapped into the answer line.

    Pure formatting: nothing is read from the data and nothing is computed. Prose
    (a sentence, a markdown block) is not bare and goes to the formatting call.
    """
    t = text.strip().strip("`").strip()
    if not t:
        return None
    try:
        value = json.loads(t)
    except ValueError:
        if "\n" in t or not _BARE.match(t) or len(t.split()) > 1:
            return None
        value = t
    if value is None:
        return None
    rec = parse_answer("ANSWER: " + json.dumps({"value": value, "flags": [], "refused": False}))
    rec.text = rec.raw = text
    return rec


# --------------------------------------------------------------------------- the adapter
def _load_dab_provider_class() -> type:
    """The DAB harness's provider class, loaded from its script (the script is not a package)."""
    path = REPO_ROOT / "scripts" / "avaloka_dab_agent.py"
    if not path.is_file():
        raise RuntimeError(f"{path} not found: the dataquery adapter reuses the DAB harness's provider")
    spec = importlib.util.spec_from_file_location("avaloka_dab_agent_provider", path)
    module = importlib.util.module_from_spec(spec)           # type: ignore[arg-type]
    spec.loader.exec_module(module)                          # type: ignore[union-attr]
    return module.OpenAICompatibleProvider


class DataQueryAnswerFn:
    name = "dataquery"

    def __init__(self, model: str, *, log: Optional[SpendLog] = None, guard: Optional[SpendGuard] = None,
                 provider_factory: Optional[Callable[..., Any]] = None, max_iterations: int = 12,
                 max_latency_s: float = 300.0, max_output_tokens: int = 4096,
                 tool_timeout_s: int = 60, reformat: bool = True) -> None:
        provider, _ = split_model(model)              # ollama / groq / openrouter only; never Anthropic
        if provider != LOCAL and guard is None:
            raise SpendRefused(f"{model} is a paid model: it needs a SpendGuard (--budget)")
        rate = rate_for(model)
        if rate is None:
            raise SpendRefused(f"no rate card for {model}; an unpriced model is not run")
        self.model, self.rate, self.log, self.guard = model, rate, log, guard
        self.model_id = model
        self.temperature = None                        # the mission's provider sets no temperature
        self.provider_factory = provider_factory
        self.max_iterations, self.max_latency_s = max_iterations, max_latency_s
        self.max_output_tokens, self.tool_timeout_s, self.reformat = max_output_tokens, tool_timeout_s, reformat

    def _provider(self, log_path: Path) -> Any:
        if self.provider_factory is not None:
            return self.provider_factory(self.model, log_path, max_output_tokens=self.max_output_tokens)
        return _load_dab_provider_class()(self.model, log_path, max_output_tokens=self.max_output_tokens)

    def __call__(self, request: AnswerRequest) -> AnswerRecord:
        meter = CallMeter()
        ctx = {"adapter": self.name, "case_id": request.case_id, "run": request.run_index}
        with tempfile.TemporaryDirectory(prefix="ka-dataquery-") as tmp:
            work = Path(tmp)
            try:
                inner = self._provider(work / "model_calls.jsonl")
            except Exception as exc:                                  # noqa: BLE001 - missing openai / key
                return AnswerRecord(error=f"provider_error: {type(exc).__name__}: {exc}")
            metered = MeteredProvider(inner, self.model, meter, log=self.log, guard=self.guard,
                                      rate=self.rate, context=ctx, max_output_tokens=self.max_output_tokens)
            tools = CaseToolRegistry(request.dataset_paths, work / "case", python_timeout_s=self.tool_timeout_s)
            pricing = PricingPolicy(self.rate.input_usd_per_mtok, self.rate.output_usd_per_mtok,
                                    self.rate.cached_input_usd_per_mtok, version=self.rate.source)
            try:
                result = DataQueryMission(metered, tools, pricing).run(DataMissionRequest(
                    task_id=f"known_answer:{request.case_id}:{request.run_index}",
                    question=request.question, database_description=SYSTEM_DESCRIPTION,
                    model=self.model, seed=request.seed, schema=source_schema(tools.tables),
                    quality=profile_frames(tools.tables),
                    limits=MissionLimits(max_latency_s=self.max_latency_s),
                    policy=MissionPolicy(max_iterations=self.max_iterations,
                                         tool_timeout_s=self.tool_timeout_s,
                                         max_output_tokens=self.max_output_tokens,
                                         enable_specialists=False)))
            finally:
                tools.close()
            meter.tool_calls = sum(1 for e in result.trajectory if e.get("kind") == "tool")   # data tools, not return_answer
            meta: dict[str, Any] = {"prompt_version": PROMPT_VERSION, "iterations": result.iterations,
                                    "termination_reason": result.termination_reason,
                                    "tool_calls": meter.tool_calls}
            if metered.refused:
                return AnswerRecord(error=f"budget_refused: {metered.refused}",
                                    meta={**meta, "metering": meter.as_dict()})
            if result.error and result.error_kind not in _NO_ANSWER_KINDS and not result.answer:
                return AnswerRecord(error=result.error[:300], meta={**meta, "metering": meter.as_dict()})
            text = result.answer or ""
            record = parse_answer(text)
            if record.meta.get("unparsed") and text.strip():
                bare = bare_answer(text)
                if bare is not None:
                    record = bare
                    meta["format_rescue"] = "bare value"
                elif self.reformat:
                    record = self._reformat(request, text, metered.inner, meter, ctx, record)
                    meta["format_rescue"] = "formatting call"
            if not text.strip():
                record.meta["unparsed"] = ""        # nothing was said: unanswered, not unreadable
                meta["no_answer"] = result.error or result.termination_reason
            # The caution sentences and codes the profiling guards put into the result are
            # code-derived: map the ones the final answer states into the canonical flag
            # vocabulary, so a caution the mission wrote scores as the flag it is.
            appended = {c for e in result.trajectory if e.get("kind") == "quality_cautions_appended"
                        for c in e.get("codes") or ()}
            derived = quality_flag_codes(result.quality, text, appended=appended)
            if derived:
                record.with_derived(derived)
                meta["quality_flags"] = list(derived)
            record.meta = {**record.meta, **meta, "model": self.model, "metering": meter.as_dict()}
            return record

    def _reformat(self, request: AnswerRequest, text: str, inner: Any, meter: CallMeter,
                  ctx: dict[str, Any], original: AnswerRecord) -> AnswerRecord:
        try:
            fmt = MeteredProvider(inner, self.model, meter, log=self.log, guard=self.guard, rate=self.rate,
                                  context=ctx, max_output_tokens=512, kind="format")
            question = request.question.split("\n\n", 1)[0]
            resp = fmt.complete(
                [{"role": "system", "content": _FORMAT_PROMPT},
                 {"role": "user", "content": f"QUESTION: {question}\n\nREPLY:\n{text[:6000]}"}],
                [], timeout_s=120)
        except Exception:                                              # noqa: BLE001 - keep the unparsed record
            return original
        again = parse_answer(resp.content or "")
        if again.meta.get("unparsed"):
            return original
        # the flag phrases of the agent's own prose still count; the formatter adds none of its own
        again.text, again.raw = text, (text + "\n" + (resp.content or "").strip())
        return again
