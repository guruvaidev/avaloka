"""The budget guard: one hard cap across providers, checked before every cell.

``budget.json`` holds the cap, the stop line (80% of it), a per-provider allocation
and what each provider has spent so far. A cell is refused when spending its
top-of-band estimate would cross the stop line or its provider's allocation. At the
stop line the guard writes ``stopped`` and refuses everything: report, then wait for
the owner.

What it can and cannot know:

* **OpenRouter**: the balance is re-read before every cell from the key endpoint
  and the credits endpoint (both read-only; the key is never printed), and the
  cell is refused if either is below the estimate. Spend is the harness's own
  observation, optionally corrected from generation ids.
* **Groq**: there is no balance or usage endpoint. Spend is *our own logs*
  (logged token usage times the rate card) and cannot be cross-checked against
  the provider. Every Groq figure here is labelled ``own_logs``.
* A call the harness could not price (``blind_calls`` > 0) makes the cell's spend
  unknowable, and the cell is recorded as void rather than as free.
"""

from __future__ import annotations

import fcntl
import json
import os
import tempfile
import urllib.request
from dataclasses import dataclass, field
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Any, Callable, Optional

DEFAULT_CAP = 50.0
STOP_FRACTION = 0.8
#: A rate card older than this is not trusted for a spend decision.
MAX_RATE_AGE_DAYS = 14


class BudgetRefused(RuntimeError):
    pass


@dataclass
class Decision:
    allowed: bool
    reason: str
    max_spend_usd: float = 0.0
    stop_and_report: bool = False
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass
class OpenRouterBalance:
    key_remaining: Optional[float]
    credits_remaining: Optional[float]
    source: str          # "live" | "unavailable"
    detail: str = ""

    @property
    def remaining(self) -> Optional[float]:
        known = [v for v in (self.key_remaining, self.credits_remaining) if v is not None]
        return min(known) if known else None


Fetcher = Callable[[], OpenRouterBalance]


def fetch_openrouter_balance(timeout: float = 15.0) -> OpenRouterBalance:
    """Read-only. Never raises, never prints or returns the key."""
    key = (os.environ.get("OPENROUTER_API_KEY") or "").strip()
    if not key:
        return OpenRouterBalance(None, None, "unavailable", "OPENROUTER_API_KEY is not set")

    def get(url: str) -> dict[str, Any]:
        req = urllib.request.Request(url, headers={"Authorization": f"Bearer {key}",
                                                   "User-Agent": "avaloka-bench/1.0"})
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode("utf-8")).get("data") or {}
    key_remaining = credits_remaining = None
    notes = []
    try:
        d = get("https://openrouter.ai/api/v1/key")
        if d.get("limit_remaining") is not None:
            key_remaining = float(d["limit_remaining"])
        elif d.get("limit") is not None and d.get("usage") is not None:
            key_remaining = float(d["limit"]) - float(d["usage"])
    except Exception as exc:                                     # noqa: BLE001
        notes.append(f"key endpoint: {type(exc).__name__}")
    try:
        d = get("https://openrouter.ai/api/v1/credits")
        if d.get("total_credits") is not None and d.get("total_usage") is not None:
            credits_remaining = float(d["total_credits"]) - float(d["total_usage"])
    except Exception as exc:                                     # noqa: BLE001
        notes.append(f"credits endpoint: {type(exc).__name__}")
    live = key_remaining is not None or credits_remaining is not None
    return OpenRouterBalance(key_remaining, credits_remaining, "live" if live else "unavailable",
                             "; ".join(notes))


def new_budget(cap: float = DEFAULT_CAP, allocations: Optional[dict[str, float]] = None) -> dict[str, Any]:
    allocations = allocations or {"groq": 20.0, "openrouter": 20.0}
    return {
        "cap_usd": cap, "stop_fraction": STOP_FRACTION, "stop_usd": round(cap * STOP_FRACTION, 6),
        "stopped": False, "stopped_reason": None,
        "providers": {p: {"allocation_usd": a, "spent_usd": 0.0,
                          "source": ("own_logs: not cross-checkable against the provider"
                                     if p == "groq" else "harness_observed / generation ids"),
                          "cells": []} for p, a in allocations.items()},
        "rates": {},   # provider -> model -> {input, output, cached_input, checked_at, source}
    }


class Budget:
    """Read-modify-write under a file lock; every write is atomic (tmp + rename)."""

    def __init__(self, path: str | Path, *, balance_fetcher: Optional[Fetcher] = None,
                 today: Optional[date] = None) -> None:
        self.path = Path(path)
        self.balance_fetcher = balance_fetcher or fetch_openrouter_balance
        self.today = today or datetime.now(timezone.utc).date()

    # -- storage -----------------------------------------------------------------
    def init(self, **kw: Any) -> dict[str, Any]:
        if self.path.exists():
            raise BudgetRefused(f"{self.path} exists; the budget is never re-initialised")
        data = new_budget(**kw)
        self._write(data)
        return data

    def load(self) -> dict[str, Any]:
        if not self.path.exists():
            raise BudgetRefused(f"no budget at {self.path}; create it with `init`")
        return json.loads(self.path.read_text())

    def _write(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=self.path.parent, prefix=".budget-")
        with os.fdopen(fd, "w") as fh:
            json.dump(data, fh, indent=2, sort_keys=True)
            fh.flush()
            os.fsync(fh.fileno())
        os.replace(tmp, self.path)

    def _locked(self):
        lock = self.path.with_name(self.path.name + ".lock")
        lock.parent.mkdir(parents=True, exist_ok=True)
        fh = open(lock, "a+")
        fcntl.flock(fh.fileno(), fcntl.LOCK_EX)
        return fh

    # -- figures -----------------------------------------------------------------
    @staticmethod
    def total_spent(data: dict[str, Any]) -> float:
        return round(sum(p["spent_usd"] for p in data["providers"].values()), 6)

    def status(self) -> dict[str, Any]:
        d = self.load()
        total = self.total_spent(d)
        return {"cap_usd": d["cap_usd"], "stop_usd": d["stop_usd"], "spent_usd": total,
                "remaining_to_stop_usd": round(d["stop_usd"] - total, 6),
                "stopped": d["stopped"] or total >= d["stop_usd"],
                "providers": {k: {"spent_usd": v["spent_usd"], "allocation_usd": v["allocation_usd"],
                                  "source": v["source"]} for k, v in d["providers"].items()}}

    def set_rate(self, provider: str, model: str, *, input_usd_per_mtok: float, output_usd_per_mtok: float,
                 cached_input_usd_per_mtok: Optional[float] = None, checked_at: str, source: str) -> None:
        """Record a rate card read from the provider's own price page. ``source`` is required."""
        if not source.strip():
            raise BudgetRefused("a rate needs the source it was read from")
        date.fromisoformat(checked_at)
        with self._locked():
            d = self.load()
            card = {"input_usd_per_mtok": input_usd_per_mtok, "output_usd_per_mtok": output_usd_per_mtok,
                    "checked_at": checked_at, "source": source}
            if cached_input_usd_per_mtok is not None:
                card["cached_input_usd_per_mtok"] = cached_input_usd_per_mtok
            d.setdefault("rates", {}).setdefault(provider, {})[model] = card
            self._write(d)

    def rate_problem(self, provider: str, model: str, rates_file: Optional[dict] = None) -> Optional[str]:
        """Why this model's rate card cannot be trusted for a spend decision, or None."""
        card = (self.load().get("rates", {}).get(provider, {}) or {}).get(model)
        source = "budget.json rates"
        if card is None and rates_file:
            card = (rates_file.get(provider) or {}).get(model)
            source = "benchmarks/catalog/provider_rates.json"
        if card is None:
            return f"no rate card for {provider}/{model}"
        try:
            checked = date.fromisoformat(str(card.get("checked_at")))
        except ValueError:
            return f"rate card for {provider}/{model} has no valid checked_at"
        age = (self.today - checked).days
        if age > MAX_RATE_AGE_DAYS:
            return (f"rate card for {provider}/{model} ({source}) was checked {age} days ago "
                    f"({checked}); re-read the provider's price and record it in budget.json 'rates'")
        return None

    # -- the decision ------------------------------------------------------------
    def authorize(self, provider: str, estimate_high_usd: float, cell_ceiling_usd: float,
                  *, use_reserve: bool = False) -> Decision:
        if estimate_high_usd is None or estimate_high_usd < 0:
            return Decision(False, "a cell needs a top-of-band cost estimate (>= 0)")
        with self._locked():
            d = self.load()
            if provider not in d["providers"]:
                return Decision(False, f"unknown provider {provider!r}; known: {sorted(d['providers'])}")
            total = self.total_spent(d)
            stop, cap = float(d["stop_usd"]), float(d["cap_usd"])
            if d["stopped"] or total >= stop:
                if not d["stopped"]:
                    d["stopped"], d["stopped_reason"] = True, f"spent ${total:.2f} reached the stop line ${stop:.2f}"
                    self._write(d)
                return Decision(False, f"STOP: spent ${total:.2f} of the ${cap:.2f} cap has reached the "
                                       f"${stop:.2f} stop line. Write the report and wait for the owner.",
                                stop_and_report=True, detail={"spent_usd": total})
            prov = d["providers"][provider]
            room_total = stop - total
            room_provider = (prov["allocation_usd"] - prov["spent_usd"]) if not use_reserve \
                else (cap - total)
            if estimate_high_usd > room_total + 1e-12:
                return Decision(False, f"refused: spent ${total:.2f} + this cell's top-of-band "
                                       f"${estimate_high_usd:.2f} would pass the ${stop:.2f} stop line",
                                detail={"spent_usd": total, "room_to_stop_usd": round(room_total, 6)})
            if estimate_high_usd > room_provider + 1e-12:
                return Decision(False, f"refused: {provider} has spent ${prov['spent_usd']:.2f} of its "
                                       f"${prov['allocation_usd']:.2f} allocation; this cell's top-of-band "
                                       f"${estimate_high_usd:.2f} does not fit (use_reserve={use_reserve})",
                                detail={"room_provider_usd": round(room_provider, 6)})
            allowed_cap = min(cell_ceiling_usd, room_total, room_provider)
            detail: dict[str, Any] = {"spent_usd": total, "room_to_stop_usd": round(room_total, 6)}
        if provider == "openrouter":
            bal = self.balance_fetcher()
            detail["openrouter_balance"] = {"key_remaining": bal.key_remaining,
                                            "credits_remaining": bal.credits_remaining,
                                            "source": bal.source}
            if bal.remaining is None:
                return Decision(False, "refused: the OpenRouter balance could not be read "
                                       f"({bal.detail or 'unavailable'}); not spending blind", detail=detail)
            if bal.remaining < estimate_high_usd:
                return Decision(False, f"refused: OpenRouter has ${bal.remaining:.2f} left (the lower of "
                                       f"key and account) and this cell's top-of-band is ${estimate_high_usd:.2f}",
                                detail=detail)
            allowed_cap = min(allowed_cap, bal.remaining)
        return Decision(True, "ok", max_spend_usd=round(allowed_cap, 6), detail=detail)

    def attempt_spent(self, provider: str, cell_id: str, attempt: int) -> float:
        """Everything recorded for one attempt, its retry rounds included."""
        return round(sum(c["usd"] for c in self.load()["providers"][provider]["cells"]
                         if c["cell_id"] == cell_id and c["attempt"] == attempt), 6)

    def record_spend(self, provider: str, cell_id: str, attempt: int, usd: float, *,
                     source: str, blind_calls: int = 0, retry_round: int = 0) -> dict[str, Any]:
        """Add a finished attempt's spend once per retry round; a second record of the same one is refused.

        Round 0 is the attempt itself. An infrastructure retry resumes the same attempt and is billed
        again for only the trials it re-ran, as round 1, 2, ...
        """
        if usd < 0:
            raise BudgetRefused("negative spend")
        with self._locked():
            d = self.load()
            prov = d["providers"][provider]
            if any(c["cell_id"] == cell_id and c["attempt"] == attempt and c.get("retry_round", 0) == retry_round
                   for c in prov["cells"]):
                raise BudgetRefused(f"spend for {cell_id} attempt {attempt} is already recorded")
            prov["spent_usd"] = round(prov["spent_usd"] + usd, 6)
            prov["cells"].append({"cell_id": cell_id, "attempt": attempt, "usd": round(usd, 6),
                                  "source": source, "blind_calls": blind_calls, "retry_round": retry_round,
                                  "at": datetime.now(timezone.utc).isoformat(timespec="seconds")})
            total = self.total_spent(d)
            if total >= d["stop_usd"]:
                d["stopped"], d["stopped_reason"] = True, f"spent ${total:.2f} reached the stop line ${d['stop_usd']:.2f}"
            self._write(d)
            return {"total_spent_usd": total, "stopped": d["stopped"]}
