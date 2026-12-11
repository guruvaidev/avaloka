"""Meter every live model call of the known-answer suite, and hold it to the spend cap.

Three jobs, kept apart:

* **Meter** (``CallMeter``): prompt and completion tokens, cost, latency and tool
  calls per run, attached to the run's record and summed in the report. A call
  whose provider returned no usage block is *blind*: its cost is unknown, never zero.
* **Log** (``SpendLog``): one JSON line per call, appended and never rewritten,
  so the suite's spend can be added to the cap's own figures.
* **Guard** (``SpendGuard``): before a paid call, the budget guard of the DAB
  protocol runner (``benchmarks/dab_protocol/budget.py``) is asked whether the
  call may be made, and afterwards told what it cost. The guard is imported, not
  copied: its stop line, its per-provider allocation, its OpenRouter balance read
  and its 14-day rate-card rule are the only ones. If the module is not in the
  tree, a paid run is refused (fail closed); a local model needs no guard.

Rates: Groq comes from ``benchmarks/catalog/provider_rates.json`` (the card is
refused when older than 14 days), OpenRouter from the vendored catalog snapshot,
Ollama costs 0 by definition. Anthropic is not a provider here at all.
"""

from __future__ import annotations

import fcntl
import json
import os
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parents[3]
RATES_FILE = REPO_ROOT / "benchmarks" / "catalog" / "provider_rates.json"

LOCAL = "ollama"
PAID = ("groq", "openrouter")
PROVIDERS = (LOCAL,) + PAID


class SpendRefused(RuntimeError):
    """A paid call was not made: no guard, a stale rate card, or the cap."""


@dataclass(frozen=True)
class Rate:
    input_usd_per_mtok: float
    output_usd_per_mtok: float
    cached_input_usd_per_mtok: Optional[float]
    source: str
    checked_at: Optional[str]

    def cost(self, prompt: int, completion: int, cached: int = 0) -> float:
        cached = min(cached, prompt)
        cached_rate = self.input_usd_per_mtok if self.cached_input_usd_per_mtok is None \
            else self.cached_input_usd_per_mtok
        return ((prompt - cached) * self.input_usd_per_mtok + cached * cached_rate
                + completion * self.output_usd_per_mtok) / 1e6

    def cost_upper(self, prompt: int, completion: int) -> float:
        """Cached tokens at the full rate: the figure a spend decision is made on."""
        return self.cost(prompt, completion, 0)


def split_model(model: str) -> tuple[str, str]:
    provider, _, ident = model.partition("/")
    if provider not in PROVIDERS or not ident:
        raise ValueError(f"model must be <provider>/<id> with provider in {sorted(PROVIDERS)}; got {model!r}")
    return provider, ident


def rate_for(model: str, rates_file: Optional[Path] = None) -> Optional[Rate]:
    """The rate for ``provider/id``, or None if there is no card for it."""
    provider, ident = split_model(model)
    if provider == LOCAL:
        return Rate(0.0, 0.0, 0.0, "local: no API cost", None)
    if provider == "groq":
        path = Path(rates_file) if rates_file else RATES_FILE
        card = (json.loads(path.read_text()).get("groq") or {}).get(ident) if path.is_file() else None
        if not card:
            return None
        return Rate(float(card["input_usd_per_mtok"]), float(card["output_usd_per_mtok"]),
                    None if card.get("cached_input_usd_per_mtok") is None
                    else float(card["cached_input_usd_per_mtok"]),
                    "benchmarks/catalog/provider_rates.json", card.get("checked_at"))
    from benchmarks.core import pricing                      # the vendored OpenRouter snapshot
    quote = pricing.price_for("openrouter", ident)
    if not quote.is_priced:
        return None
    snapshot = pricing.load_snapshot().get("fetched_at")
    return Rate(quote.prompt_usd_per_1m, quote.completion_usd_per_1m, None,
                "benchmarks/catalog/openrouter_models.json", snapshot)


@dataclass
class CallMeter:
    """What one run (one adapter call) used. ``cost_usd`` is None once any call was blind."""

    calls: int = 0
    prompt_tokens: int = 0
    completion_tokens: int = 0
    cached_tokens: int = 0
    cost_usd: Optional[float] = 0.0
    blind_calls: int = 0
    tool_calls: int = 0
    latency_s: float = 0.0
    cost_source: str = ""

    def add(self, *, prompt: Optional[int], completion: Optional[int], cached: int = 0,
            cost: Optional[float], latency_s: float, source: str) -> None:
        self.calls += 1
        self.latency_s += latency_s
        self.cost_source = source
        if prompt is None or completion is None:
            self.blind_calls += 1
            self.cost_usd = None
            return
        self.prompt_tokens += prompt
        self.completion_tokens += completion
        self.cached_tokens += cached
        if cost is None:
            self.blind_calls += 1
            self.cost_usd = None
        elif self.cost_usd is not None:
            self.cost_usd = round(self.cost_usd + cost, 8)

    def as_dict(self) -> dict[str, Any]:
        return {"calls": self.calls, "prompt_tokens": self.prompt_tokens,
                "completion_tokens": self.completion_tokens, "cached_tokens": self.cached_tokens,
                "cost_usd": self.cost_usd, "cost_source": self.cost_source,
                "blind_calls": self.blind_calls, "tool_calls": self.tool_calls,
                "latency_s": round(self.latency_s, 3)}


class SpendLog:
    """Append-only JSONL of every live call. Never rewritten; each line carries a run id."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.session = uuid.uuid4().hex[:12]

    def append(self, **fields: Any) -> None:
        line = json.dumps({"at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
                           "suite": "known_answer", "session": self.session, **fields},
                          sort_keys=True, default=str)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with open(self.path, "a", encoding="utf-8") as fh:
            fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
            fh.write(line + "\n")
            fh.flush()
            os.fsync(fh.fileno())

    def entries(self) -> list[dict[str, Any]]:
        if not self.path.is_file():
            return []
        return [json.loads(l) for l in self.path.read_text().splitlines() if l.strip()]

    def total_usd(self) -> Optional[float]:
        """Sum of the logged costs; None if any logged call was blind."""
        costs = [e.get("cost_usd") for e in self.entries()]
        return None if any(c is None for c in costs) else round(sum(costs), 8)


def _budget_class():
    try:
        from benchmarks.dab_protocol.budget import Budget, BudgetRefused
    except ImportError as exc:
        raise SpendRefused(
            "a paid model needs the DAB protocol runner's budget guard (benchmarks/dab_protocol/budget.py), "
            f"which is not in this tree ({type(exc).__name__}). Refusing to spend without it.") from exc
    return Budget, BudgetRefused


@dataclass
class SpendGuard:
    """The cap, for one paid model. Built by ``preflight`` so a bad card refuses the whole run."""

    model: str
    rate: Rate
    budget: Any
    budget_refused: type
    session: str = field(default_factory=lambda: uuid.uuid4().hex[:10])
    n: int = 0

    @classmethod
    def preflight(cls, model: str, budget_path: Optional[str | Path], *,
                  rates_file: Optional[Path] = None, today=None, balance_fetcher=None) -> "SpendGuard":
        provider, ident = split_model(model)
        if provider == LOCAL:
            raise ValueError("a local model needs no spend guard")
        if not budget_path:
            raise SpendRefused(f"{model} is a paid model: pass --budget <budget.json> so the run "
                               "counts against the spend cap")
        Budget, Refused = _budget_class()
        kw: dict[str, Any] = {}
        if balance_fetcher is not None:
            kw["balance_fetcher"] = balance_fetcher
        if today is not None:
            kw["today"] = today
        budget = Budget(budget_path, **kw)
        try:
            budget.load()
        except Refused as exc:
            raise SpendRefused(str(exc)) from exc
        rates_path = Path(rates_file) if rates_file else RATES_FILE
        rates = json.loads(rates_path.read_text()) if rates_path.is_file() else None
        if provider == "groq":
            problem = budget.rate_problem("groq", ident, rates)       # the 14-day rule, exactly as the DAB runner
            if problem:
                raise SpendRefused(problem)
        rate = rate_for(model, rates_file)
        card = (budget.load().get("rates", {}).get(provider, {}) or {}).get(ident)
        if card:                      # the guard's own card wins, as it does in rate_problem
            rate = Rate(float(card["input_usd_per_mtok"]), float(card["output_usd_per_mtok"]),
                        card.get("cached_input_usd_per_mtok"), "budget.json rates", card.get("checked_at"))
        if rate is None:
            raise SpendRefused(f"no rate card for {model}; an unpriced model is not run")
        return cls(model, rate, budget, Refused)

    def authorize(self, est_prompt_tokens: int, max_completion_tokens: int) -> None:
        """Ask the guard before a call, on the top-of-band cost of this one call."""
        provider, _ = split_model(self.model)
        high = self.rate.cost_upper(est_prompt_tokens, max_completion_tokens)
        decision = self.budget.authorize(provider, high, high)
        if not decision.allowed:
            raise SpendRefused(decision.reason)

    def record(self, label: str, usd: float, *, blind_calls: int = 0) -> None:
        provider, _ = split_model(self.model)
        self.n += 1
        try:
            self.budget.record_spend(provider, f"known_answer/{self.session}/{label}", self.n, usd,
                                     source="own_logs: usage x rate card (cached tokens at the full rate)",
                                     blind_calls=blind_calls)
        except self.budget_refused as exc:
            raise SpendRefused(str(exc)) from exc


def estimate_tokens(text: str) -> int:
    """A deliberately high token estimate (2.5 characters per token) for a spend decision."""
    return int(len(text) / 2.5) + 1


class Stopwatch:
    def __enter__(self) -> "Stopwatch":
        self.t0 = time.perf_counter()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.seconds = time.perf_counter() - self.t0
