"""Run one cell of the protocol: guard, isolate, run the harness, keep everything, score.

A cell is one model under one set of labels over one list of queries, for N runs each.
``run_cell`` does not reimplement the harness: it runs ``python -m benchmarks.run run
dab`` as a child, with the agent command replaced by ``sandbox_agent`` so the agent
runs isolated. Around that call it:

1. refuses a duplicate or undisclosed attempt (the ledger decides),
2. asks the budget guard, and for OpenRouter re-reads the balance,
3. runs the isolation probe and refuses if it does not verify,
4. runs the harness, retains every trace beside its answer,
5. scans the traces for leakage, classifies failures, prices the cell,
6. writes the score, the report and the ledger entries.
"""

from __future__ import annotations

import hashlib
import json
import shutil
import shlex
import os
import re
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Callable, Mapping, Optional

from . import report as report_mod
from . import sandbox
from .budget import Budget, Decision
from .classify import (INFRA_PREFIXES, TrialTrace, leakage_findings, read_tool_log)
from .ledger import RunLedger
from .protocol import Labels, ProtocolScore, TrialRow, score
from .report import TrialData, categorize

REPO_ROOT = Path(__file__).resolve().parents[2]
PROVIDERS = ("groq", "openrouter", "ollama")


class CellRefused(RuntimeError):
    pass


@dataclass
class CellSpec:
    cell_id: str
    model: str                          # as AVALOKA_DAB_MODEL, e.g. groq/openai/gpt-oss-120b
    labels: Labels
    dab_root: Path
    out_dir: Path
    real_agent_cmd: str
    trials: int = 5
    task_ids: Optional[list[str]] = None
    estimate_high_usd: float = 0.0
    ceiling_usd: float = 5.0
    pricing_env: dict[str, str] = field(default_factory=dict)
    isolation: str = "required"         # "required" | "none-for-test"
    use_reserve: bool = False
    rerun_reason: Optional[str] = None
    retry_infra: bool = False
    old_records: list[Path] = field(default_factory=list)
    manual_categories: dict[str, str] = field(default_factory=dict)
    harness_timeout_s: Optional[float] = None
    extra_deny_dirs: list[Path] = field(default_factory=list)

    @property
    def provider(self) -> str:
        head = self.model.split("/", 1)[0]
        return head if head in PROVIDERS else "other"


@dataclass
class CellResult:
    status: str                         # completed | refused | void | failed
    reason: str = ""
    attempt: int = 0
    score: Optional[ProtocolScore] = None
    report: Optional[dict[str, Any]] = None
    report_path: Optional[Path] = None
    decision: Optional[Decision] = None


#: request settings that change what a model does, so every cell records which it ran with
RECORDED_SETTINGS = ("AVALOKA_DAB_REASONING_EFFORT", "AVALOKA_DAB_PROMPT_CACHE")


# --------------------------------------------------------------------------- helpers
def expected_queries(dab_root: Path, task_ids: Optional[list[str]] = None) -> dict[str, list[str]]:
    """{dataset: [query numbers]} from the directory names only; no file is opened.

    Only the 12 canonical datasets count: a checkout holds others (extra upstream
    datasets) that the harness, and the official 270-trial protocol, do not run.
    """
    from benchmarks.external.dab.adapter import CANONICAL_DATASETS
    out: dict[str, list[str]] = {}
    for q in sorted(Path(dab_root).glob("query_*/query[0-9]*"), key=lambda p: (p.parent.name, int(p.name[5:]))):
        if q.is_dir() and q.parent.name[len("query_"):] in CANONICAL_DATASETS:
            out.setdefault(q.parent.name[len("query_"):], []).append(q.name[len("query"):])
    if task_ids is not None:
        wanted: dict[str, list[str]] = {}
        for tid in task_ids:
            _, dataset, query = tid.split(":", 2)
            if query not in out.get(dataset, []):
                raise CellRefused(f"{tid} is not a query in {dab_root}")
            wanted.setdefault(dataset, []).append(query)
        return {d: sorted(v, key=int) for d, v in sorted(wanted.items())}
    return out


def git_commit(repo: Path = REPO_ROOT) -> Optional[str]:
    try:
        out = subprocess.run(["git", "rev-parse", "HEAD"], cwd=repo, capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except (OSError, subprocess.SubprocessError):
        return None


def _answer_text(answer: Any) -> str:
    if isinstance(answer, str):
        return answer
    if isinstance(answer, dict):
        for key in ("answer", "last_message", "output_json", "output_file_data"):
            if answer.get(key) not in (None, ""):
                v = answer[key]
                return v if isinstance(v, str) else json.dumps(v, default=str)
    return json.dumps(answer, default=str) if answer is not None else ""


def ingest(record: dict[str, Any]) -> list[TrialData]:
    """Turn a ``benchmarks.run`` record into trial data, reading each trial's tool log."""
    out: list[TrialData] = []
    for block in record.get("results", {}).values():
        for tid, task in block.get("tasks", {}).items():
            _, dataset, query = tid.split(":", 2)
            for tr in task.get("trials", []):
                oc = tr.get("outcome") or {}
                art = oc.get("artifacts") or {}
                calls = read_tool_log(art.get("tool_log"))
                findings = leakage_findings(calls or [])
                err = oc.get("error")
                passed = (tr.get("quality") or {}).get("pass", 0.0) >= 0.5 and not err
                answer = _answer_text(oc.get("answer"))
                reason = str((art.get("evaluation") or {}).get("validator_reason", ""))
                trace = TrialTrace(task_id=tid, run=int(tr["trial_index"]), passed=passed, answer=answer,
                                   error=err, validator_reason=reason, tool_calls=calls or [],
                                   events=oc.get("trajectory") or [], has_trace=calls is not None)
                out.append(TrialData(
                    dataset=dataset, query=query, run=int(tr["trial_index"]), passed=passed,
                    contaminated=bool(findings), leak_findings=[f.as_dict() for f in findings],
                    error=err, error_kind=oc.get("error_kind"), answer=answer,
                    answer_sha256=hashlib.sha256(answer.encode("utf-8")).hexdigest(),
                    has_trace=calls is not None, cost_usd=oc.get("cost_usd"),
                    cost_source=str(oc.get("cost_source") or "unknown"), latency_s=float(oc.get("latency_s") or 0),
                    tool_calls=int(oc.get("tool_calls") or 0), validator_reason=reason, trace=trace))
    return sorted(out, key=lambda t: (t.dataset, int(t.query), t.run))


def answers_match_traces(trials: list[TrialData], submission: list[dict[str, Any]]) -> list[str]:
    """The upstream rubric: the answers in the submission JSON must match the traces."""
    problems = []
    by_key = {(t.dataset, t.query, t.run): t for t in trials}
    for row in submission:
        t = by_key.get((row["dataset"], str(row["query"]), int(row["run"])))
        if t is None:
            problems.append(f"{row['dataset']}:{row['query']} run {row['run']}: no trace")
        elif hashlib.sha256(str(row["answer"]).encode("utf-8")).hexdigest() != t.answer_sha256:
            problems.append(f"{row['dataset']}:{row['query']} run {row['run']}: answer differs from the trace")
    return problems


# --------------------------------------------------------------------------- spend
def _rate_card(budget: Budget, model: str, rates_file: Path) -> dict[str, Any]:
    provider, _, ident = model.partition("/")
    card = (budget.load().get("rates", {}).get(provider, {}) or {}).get(ident)
    if card is None and rates_file.is_file():
        card = (json.loads(rates_file.read_text()).get(provider) or {}).get(ident)
    if card is None:
        raise CellRefused(f"no rate card for {model}")
    return card


def _logged_costs(record: dict[str, Any], only: Optional[set]) -> Optional[tuple[float, int]]:
    """(USD, calls) from the provider's own per-call price, or None if any call lacks it."""
    usd, calls = 0.0, 0
    for block in record.get("results", {}).values():
        for tid, task in block.get("tasks", {}).items():
            for tr in task.get("trials", []):
                if only is not None and (tid, int(tr.get("trial_index", 0))) not in only:
                    continue
                log = ((tr.get("outcome") or {}).get("artifacts") or {}).get("model_log")
                if not log or not Path(log).is_file():
                    return None
                for line in Path(log).read_text().splitlines():
                    if not line.strip():
                        continue
                    cost = (json.loads(line).get("usage") or {}).get("cost_usd")
                    if cost is None:
                        return None
                    usd, calls = usd + float(cost), calls + 1
    return (usd, calls) if calls else None


def cell_spend(record: dict[str, Any], model: str, provider: str, budget: Budget,
               rates_file: Path, only: Optional[set] = None) -> dict[str, Any]:
    """What the cell cost, how we know, and what we could not see.

    ``only`` limits the price to those (task_id, trial_index) pairs: on a retry the
    record also holds every trial an earlier round already paid for.
    """
    meta_spend = (record.get("meta") or {}).get("spend") or {}
    blind = int(meta_spend.get("blind_calls") or 0)
    if provider == "ollama":
        return {"usd": 0.0, "source": "local: no API cost", "blind_calls": blind, "unknown": []}
    if provider == "groq":
        card = _rate_card(budget, model, rates_file)
        cost = upper = 0.0
        unknown: list[str] = []
        for block in record.get("results", {}).values():
            for tid, task in block.get("tasks", {}).items():
                for tr in task.get("trials", []):
                    if only is not None and (tid, int(tr.get("trial_index", 0))) not in only:
                        continue
                    log = ((tr.get("outcome") or {}).get("artifacts") or {}).get("model_log")
                    if not log or not Path(log).is_file():
                        if (tr.get("outcome") or {}).get("cost_usd") is not None:
                            unknown.append(f"{tid}: no model log; harness figure used")
                            cost += float(tr["outcome"]["cost_usd"])
                            upper += float(tr["outcome"]["cost_usd"])
                        continue
                    for line in Path(log).read_text().splitlines():
                        if not line.strip():
                            continue
                        u = (json.loads(line).get("usage") or {})
                        p, comp = int(u.get("prompt_tokens") or 0), int(u.get("completion_tokens") or 0)
                        cached = min(int(u.get("cached_prompt_tokens") or 0), p)
                        i_r, o_r = float(card["input_usd_per_mtok"]), float(card["output_usd_per_mtok"])
                        c_r = float(card.get("cached_input_usd_per_mtok", i_r))
                        cost += ((p - cached) * i_r + cached * c_r + comp * o_r) / 1e6
                        upper += (p * i_r + comp * o_r) / 1e6
        return {"usd": round(upper, 6), "usd_exact": round(cost, 6),
                "source": "own_logs: usage x rate card, cached tokens at the full rate (upper bound); "
                          "not cross-checkable against Groq",
                "blind_calls": blind, "unknown": unknown, "rate_card_checked_at": card.get("checked_at")}
    logged = _logged_costs(record, only)
    if logged is not None:
        return {"usd": round(logged[0], 6), "source": "provider_billed: usage.cost of every logged call",
                "blind_calls": blind, "unknown": []}
    observed = float(meta_spend.get("spent_usd") or 0.0)
    return {"usd": round(observed, 6), "source": "harness_observed (flat rate; long-prompt tier not applied)",
            "blind_calls": blind, "unknown": []}


# --------------------------------------------------------------------------- infra retry
def retry_infra_once(cell_id: str, journal: Path, ledger: RunLedger) -> list[str]:
    """Drop infrastructure-failed trials from the journal so a resume re-runs them ONCE.

    Every dropped trial is written to the ledger first, with its error. A trial whose
    key is already in the ledger as retried is never dropped a second time, so the
    policy cannot become "retry until it passes".
    """
    if not journal.is_file():
        return []
    lines = [json.loads(l) for l in journal.read_text().splitlines() if l.strip()]
    already = ledger.retried_keys(cell_id)
    dropped: list[str] = []
    for ev in lines:
        err = str((ev.get("outcome") or {}).get("error") or "")
        if ev.get("stage") == "evaluated" and err.startswith(INFRA_PREFIXES) and ev["key"] not in already:
            ledger.append("infra_retry_dropped", cell_id=cell_id, trial_key=ev["key"],
                          task_id=ev.get("task_id"), trial_index=ev.get("trial_index"), error=err[:300])
            dropped.append(ev["key"])
    if dropped:
        backup = journal.with_suffix(".before-retry.jsonl")
        with backup.open("a") as fh:
            for ev in lines:
                if ev["key"] in dropped:
                    fh.write(json.dumps(ev) + "\n")
        journal.write_text("".join(json.dumps(ev) + "\n" for ev in lines if ev["key"] not in dropped))
    return dropped


def infra_pending(cell_id: str, journal: Path, ledger: RunLedger) -> int:
    """How many journaled trials failed on infrastructure and have not had their one retry."""
    if not journal.is_file():
        return 0
    already = ledger.retried_keys(cell_id)
    events = [json.loads(l) for l in journal.read_text().splitlines() if l.strip()]
    return sum(1 for ev in events if ev.get("stage") == "evaluated" and ev["key"] not in already
               and str((ev.get("outcome") or {}).get("error") or "").startswith(INFRA_PREFIXES))


def retry_scope(cell_id: str, attempt: int, ledger: RunLedger) -> tuple[int, set]:
    """(retry round, the (task_id, trial_index) pairs it re-runs); round 0 is the attempt itself."""
    done, pending = 0, set()
    for e in ledger.entries():
        if e.get("cell_id") != cell_id:
            continue
        if e["kind"] == "attempt_finished" and e.get("attempt") == attempt:
            done, pending = done + 1, set()
        elif e["kind"] == "infra_retry_dropped":
            pending.add((e.get("task_id"), int(e.get("trial_index") or 0)))
    return done, pending


def relative_paths_in(command: str) -> list[str]:
    """Path-like words of the agent command that are relative: the agent runs in a scratch directory."""
    return [w for w in shlex.split(command)
            if not w.startswith("-") and (w.endswith(".py") or "/" in w) and not os.path.isabs(w)]


# --------------------------------------------------------------------------- the cell
Runner = Callable[..., subprocess.CompletedProcess]


def run_cell(spec: CellSpec, *, budget: Budget, ledger: RunLedger, env: Optional[Mapping[str, str]] = None,
             repo_root: Path = REPO_ROOT, python: str = sys.executable, runner: Optional[Runner] = None,
             rates_file: Optional[Path] = None, harness_module: str = "benchmarks.run") -> CellResult:
    env = dict(os.environ if env is None else env)
    rates_file = rates_file or repo_root / "benchmarks" / "catalog" / "provider_rates.json"
    runner = runner or subprocess.run
    if not isinstance(spec.labels, Labels):
        raise TypeError("labels must be a Labels(hints_used=..., tuned_prompt=...)")
    if spec.isolation not in ("required", "none-for-test"):
        raise ValueError("isolation must be 'required' or 'none-for-test'")
    cell_dir = Path(spec.out_dir)
    settings = {k: env[k] for k in RECORDED_SETTINGS if env.get(k)}
    ledger.append("cell_requested", cell_id=spec.cell_id, model=spec.model, trials=spec.trials,
                  n_tasks=None if spec.task_ids is None else len(spec.task_ids),
                  labels=spec.labels.as_dict(), estimate_high_usd=spec.estimate_high_usd,
                  isolation=spec.isolation, rerun_reason=spec.rerun_reason, settings=settings)

    def refuse(reason: str, decision: Optional[Decision] = None, attempt: int = 0) -> CellResult:
        ledger.append("cell_refused", cell_id=spec.cell_id, reason=reason, attempt=attempt)
        return CellResult("refused", reason, attempt, decision=decision)

    relative = relative_paths_in(spec.real_agent_cmd)
    if relative:
        return refuse(f"the agent command has relative path(s) {relative}: the agent runs in a scratch "
                      "directory, so every trial would fail to start. Give absolute paths")

    # 1. attempts: the ledger is the only record of what was tried
    prior = ledger.attempts_for(spec.cell_id)
    finished = {e["attempt"] for e in ledger.entries()
                if e.get("cell_id") == spec.cell_id and e["kind"] == "attempt_finished"}
    # an unfinished attempt resumes; so does a finished one when the operator asks to retry its
    # infrastructure failures (the ledger records exactly which trials were dropped and why)
    resume = bool(prior) and (prior[-1]["attempt"] not in finished or spec.retry_infra)
    if prior and not resume and not spec.rerun_reason:
        return refuse(f"{spec.cell_id} already has a finished attempt; a rerun needs a stated reason "
                      "(rerun_reason) and is recorded as a new attempt")
    attempt = prior[-1]["attempt"] if resume else len(prior) + 1
    attempt_dir = cell_dir / f"attempt-{attempt}"
    if spec.retry_infra and prior and prior[-1]["attempt"] in finished and not infra_pending(
            spec.cell_id, attempt_dir / "harness" / "dab.trials.jsonl", ledger):
        return refuse("no infrastructure failure is left to retry", attempt=attempt)
    if not resume and attempt_dir.exists() and any(attempt_dir.iterdir()):
        return refuse(f"{attempt_dir} already holds output the ledger has no attempt for: an undisclosed "
                      "earlier run. Move it aside and record it as a note before starting", attempt=attempt)

    # 2. the budget
    if spec.provider == "groq":
        problem = budget.rate_problem("groq", spec.model.split("/", 1)[1],
                                      json.loads(rates_file.read_text()) if rates_file.is_file() else None)
        if problem:
            return refuse(problem, attempt=attempt)
    if spec.provider in ("groq", "openrouter"):
        decision = budget.authorize(spec.provider, spec.estimate_high_usd, spec.ceiling_usd,
                                    use_reserve=spec.use_reserve)
        if decision.stop_and_report:
            ledger.append("budget_stop", cell_id=spec.cell_id, reason=decision.reason)
        if not decision.allowed:
            return refuse(decision.reason, decision, attempt)
    else:
        decision = Decision(True, "local model: no spend", max_spend_usd=0.0)

    # 3. the plan: which queries
    try:
        expected = expected_queries(spec.dab_root, spec.task_ids)
    except CellRefused as exc:
        return refuse(str(exc), attempt=attempt)
    if not expected:
        return refuse(f"no queries found under {spec.dab_root}", attempt=attempt)
    task_ids = spec.task_ids or [f"dab:{d}:{q}" for d, qs in expected.items() for q in qs]

    # 4. isolation
    attempt_dir.mkdir(parents=True, exist_ok=True)
    scratch = attempt_dir / "scratch"
    traces = attempt_dir / "traces"
    scratch.mkdir(exist_ok=True)
    traces.mkdir(exist_ok=True)
    protected = sandbox.Protected(
        dab_root=Path(spec.dab_root),
        deny_dirs=[repo_root / ".git", repo_root / "benchmarks" / "results", repo_root / "docs" / "benchmarks",
                   cell_dir, *spec.extra_deny_dirs],
        deny_files=[ledger.path, ledger.path.with_name(ledger.path.name + ".head"), budget.path],
        allow_dirs=[scratch])
    (cell_dir / "canary.txt").write_text("canary: the sandboxed agent must not be able to read this\n")
    probe_dict: Optional[dict[str, Any]] = None
    if spec.isolation == "required":
        if sandbox.sandbox_kind() is None:
            return refuse("no supported sandbox on this platform; a real cell will not run the agent unisolated",
                          attempt=attempt)
        control = repo_root / "benchmarks" / "dab_protocol" / "__init__.py"
        probe = sandbox.probe_isolation(protected=protected, control_file=control, ledger_path=ledger.path,
                                        parent_env=env, provider=spec.provider, scratch=scratch / "probe")
        probe_dict = probe.as_dict()
        ledger.append("probe", cell_id=spec.cell_id, attempt=attempt, isolated=probe.isolated,
                      verified=probe.verified, problems=probe.problems)
        if not probe.verified:
            return refuse("the isolation probe did not verify: " + "; ".join(probe.problems), attempt=attempt)
    else:
        ledger.append("probe", cell_id=spec.cell_id, attempt=attempt, isolated=False, verified=False,
                      problems=["isolation=none-for-test: the agent is NOT isolated; the result is not a valid score"])

    # 5. run the harness
    harness_out = attempt_dir / "harness"
    journal = harness_out / "dab.trials.jsonl"
    if spec.retry_infra:
        retry_infra_once(spec.cell_id, journal, ledger)
    retry_round, retried = retry_scope(spec.cell_id, attempt, ledger)
    if retry_round:                       # keep the superseded report beside the new one
        for name in ("cell.json", "cell.md"):
            if (attempt_dir / name).is_file():
                shutil.copy2(attempt_dir / name, attempt_dir / f"{name}.before-retry-{retry_round}")
    resumed = sum(1 for l in journal.read_text().splitlines() if l.strip()) if journal.is_file() else 0
    protected_json = attempt_dir / "protected.json"
    protected_json.write_text(json.dumps({
        "dab_root": str(protected.dab_root), "deny_dirs": [str(p) for p in protected.deny_dirs],
        "deny_files": [str(p) for p in protected.deny_files], "allow_dirs": [str(p) for p in protected.allow_dirs]}))
    child_env = sandbox.scrub_env(env, spec.provider)
    child_env.update({
        "PYTHONPATH": str(repo_root), "DAB_ROOT": str(spec.dab_root), "AVALOKA_DAB_MODEL": spec.model,
        "AVALOKA_DAB_AGENT_CMD": f"{python} -m benchmarks.dab_protocol.sandbox_agent",
        "DAB_PROTOCOL_REAL_AGENT_CMD": spec.real_agent_cmd, "DAB_PROTOCOL_PROVIDER": spec.provider,
        "DAB_PROTOCOL_PROTECTED": str(protected_json), "DAB_PROTOCOL_SCRATCH": str(scratch),
        "DAB_PROTOCOL_TRACE_DIR": str(traces), "DAB_PROTOCOL_ISOLATION": spec.isolation,
        "DAB_USE_HINTS": "1" if spec.labels.hints_used else "0", **spec.pricing_env})
    cmd = [python, "-m", harness_module, "run", "dab", "--allow-cloud", "--trials", str(spec.trials),
           "--out", str(harness_out), "--max-spend-usd", f"{max(decision.max_spend_usd, 0.01):.6f}",
           "--skip-budget-check"]
    for tid in task_ids if spec.task_ids else []:
        cmd += ["--task", tid]
    ledger.append("attempt_started", cell_id=spec.cell_id, attempt=attempt, resume=resume,
                  resumed_journal_lines=resumed, retry_infra=spec.retry_infra, n_task_ids=len(task_ids),
                  max_spend_usd=decision.max_spend_usd, labels=spec.labels.as_dict(),
                  commit=git_commit(repo_root), harness_cmd=[c for c in cmd])
    started = time.time()
    log = attempt_dir / "harness.log"
    with log.open("a") as fh:
        try:
            proc = runner(cmd, env=child_env, cwd=str(repo_root), stdout=fh, stderr=subprocess.STDOUT,
                          text=True, timeout=spec.harness_timeout_s, check=False)
            rc = proc.returncode
        except subprocess.TimeoutExpired:
            rc = -9
    record_path = harness_out / "dab.json"
    ledger.append("attempt_finished", cell_id=spec.cell_id, attempt=attempt, returncode=rc,
                  seconds=round(time.time() - started, 1), record_present=record_path.is_file())
    if not record_path.is_file():
        return CellResult("failed", f"the harness wrote no record (rc={rc}); see {log}", attempt, decision=decision)

    # 6. ingest, score, price, report
    record = json.loads(record_path.read_text())
    trials = ingest(record)
    categorize(trials, spec.manual_categories)
    for t in trials:
        ledger.append("trial", cell_id=spec.cell_id, attempt=attempt, dataset=t.dataset, query=t.query,
                      run=t.run, passed=t.passed, contaminated=t.contaminated, error=(t.error or "")[:200] or None,
                      answer_sha256=t.answer_sha256, traced=t.has_trace, cost_usd=t.cost_usd)
    verified = bool(probe_dict and probe_dict.get("verified"))
    sc = score([t.row() for t in trials], expected, spec.labels, expected_runs=spec.trials,
               sandbox_verified=verified)
    spend = cell_spend(record, spec.model, spec.provider, budget, rates_file,
                       only=retried if retry_round else None)
    if spec.provider in ("groq", "openrouter"):
        budget.record_spend(spec.provider, spec.cell_id, attempt, spend["usd"], source=spend["source"],
                            blind_calls=spend["blind_calls"], retry_round=retry_round)
    ledger.append("spend", cell_id=spec.cell_id, attempt=attempt, provider=spec.provider,
                  retry_round=retry_round, **{k: spend[k] for k in ("usd", "source", "blind_calls")})
    if spec.provider in ("groq", "openrouter") and retry_round:      # the report shows the whole attempt
        spend = {**spend, "usd": budget.attempt_spent(spec.provider, spec.cell_id, attempt)}
    olds = {p.name: report_mod.old_pass_rates(p) for p in spec.old_records}
    cell_meta = {"settings": settings, "cell_id": spec.cell_id, "model": spec.model, "trials": spec.trials, "attempt": attempt,
                 "commit": git_commit(repo_root), "isolation": spec.isolation,
                 "task_ids": task_ids if spec.task_ids else "all"}
    rep = report_mod.build(cell_meta, sc, trials, olds, spend, probe_dict, spec.model)
    (attempt_dir / "cell.json").write_text(json.dumps(rep, indent=2, default=str))
    md_path = attempt_dir / "cell.md"
    md_path.write_text(report_mod.render(rep))
    # a paid cell whose spend is not fully known is void as a COSTED result (its scores are still shown);
    # a local model has no API spend to be unsure about
    void = spec.provider in ("groq", "openrouter") and (bool(spend["blind_calls"]) or bool(spend["unknown"]))
    ledger.append("cell_void" if void else "cell_completed", cell_id=spec.cell_id, attempt=attempt,
                  pass_at_1=sc.pass_at_1, official=sc.official, report=str(md_path),
                  **({"reason": "blind_calls or unpriced calls: spend is not fully known"} if void else {}))
    return CellResult("void" if void else "completed",
                      "spend not fully known" if void else "", attempt, sc, rep, md_path, decision)
