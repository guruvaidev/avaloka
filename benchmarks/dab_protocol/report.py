"""The per-cell report: what was measured, what was not, and what cannot be trusted.

Every section carries one marker, so a number is never read as more than it is:

* ``measured``  the quantity was observed under the conditions the label claims
* ``vacuous``   a figure exists but cannot discriminate (no isolation verified, a
                free local model's zero cost, a fake model)
* ``skipped``   not computed, with the reason
* ``untraced``  the figure exists but the evidence behind it is missing or partial
"""

from __future__ import annotations

import json
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

from .classify import Category, TrialTrace, classify_trial
from .protocol import ProtocolScore, TrialRow, answer_hygiene

MEASURED, VACUOUS, SKIPPED, UNTRACED = "measured", "vacuous", "skipped", "untraced"


@dataclass
class TrialData:
    """Everything the report needs about one trial, gathered once by ``cell.ingest``."""

    dataset: str
    query: str
    run: int
    passed: bool
    contaminated: bool
    leak_findings: list[dict[str, str]]
    error: Optional[str]
    error_kind: Optional[str]
    answer: str
    answer_sha256: str
    has_trace: bool
    cost_usd: Optional[float]
    cost_source: str
    latency_s: float
    tool_calls: int
    validator_reason: str
    trace: Optional[TrialTrace] = None
    category: Optional[Category] = None

    @property
    def task_id(self) -> str:
        return f"dab:{self.dataset}:{self.query}"

    def row(self) -> TrialRow:
        return TrialRow(self.dataset, self.query, self.run, self.passed, self.contaminated,
                        self.error, self.answer, self.has_trace)


def categorize(trials: list[TrialData], manual: Optional[dict[str, str]] = None) -> None:
    for t in trials:
        if t.trace is not None:
            t.category = classify_trial(t.trace, manual)


def old_pass_rates(path: Path) -> dict[str, float]:
    """{task id: pass rate} from an earlier ``benchmarks.run`` record."""
    record = json.loads(Path(path).read_text())
    out: dict[str, float] = {}
    for block in record.get("results", {}).values():
        for tid, task in block.get("tasks", {}).items():
            trials = task.get("trials") or []
            if trials:
                out[tid] = sum(1 for t in trials if (t.get("quality") or {}).get("pass", 0) >= 0.5
                               and not (t.get("outcome") or {}).get("error")) / len(trials)
    return out


def flips(new: dict[str, float], old: dict[str, float]) -> dict[str, Any]:
    """Queries whose outcome changed against an older run.

    The older runs here are single trials, so "old" is 0 or 1 and "new" is a rate over
    several runs. flip_up: failed before, passes in at least half of the new runs.
    flip_down: passed before, passes in fewer than half now. unstable: neither always
    passes nor always fails in the new runs.
    """
    up = sorted(t for t, r in new.items() if t in old and old[t] < 0.5 <= r)
    down = sorted(t for t, r in new.items() if t in old and old[t] >= 0.5 > r)
    return {"compared": sum(1 for t in new if t in old), "flip_up": up, "flip_down": down,
            "unstable_in_new": sorted(t for t, r in new.items() if 0 < r < 1),
            "not_in_old": sorted(t for t in new if t not in old)}


def build(cell: dict[str, Any], score: ProtocolScore, trials: list[TrialData],
          old_records: dict[str, dict[str, float]], spend: dict[str, Any],
          probe: Optional[dict[str, Any]], model: str) -> dict[str, Any]:
    """The report as data. ``render`` turns it into Markdown."""
    n = len(trials)
    traced = sum(1 for t in trials if t.has_trace)
    isolated = bool(probe and probe.get("verified"))
    local = model.startswith("ollama/")
    cats = Counter((t.category.name, t.category.method) for t in trials if t.category)
    infra = Counter((t.error or "").split(":", 1)[0] for t in trials
                    if (t.error or "").startswith(("provider_error", "sut_start_error",
                                                   "provisioning_error", "timeout")))
    pass_marker = (SKIPPED if n == 0 else UNTRACED if traced < n else
                   MEASURED if isolated else VACUOUS)
    why_pass = {SKIPPED: "no trial ran", UNTRACED: f"{n - traced} of {n} trials have no trace",
                VACUOUS: "isolation was not verified by the probe: the score cannot be called clean",
                MEASURED: "isolated, every trial traced"}[pass_marker]
    new_rates = {tid: sum(1 for t in trials if t.task_id == tid and t.passed and not t.contaminated)
                 / max(1, sum(1 for t in trials if t.task_id == tid))
                 for tid in {t.task_id for t in trials}}
    hygiene = [answer_hygiene(t.answer) for t in trials]
    passes_at_risk = sum(1 for t, h in zip(trials, hygiene) if t.passed and not h.ok)
    cost_known = [t.cost_usd for t in trials if t.cost_usd is not None]
    total_cost = spend.get("usd")
    markers = {
        "score": {"marker": pass_marker, "why": why_pass},
        "traces": {"marker": MEASURED if traced == n and n else UNTRACED if n else SKIPPED,
                   "why": f"{traced} of {n} trials retained a trace"},
        "leakage_scan": {"marker": MEASURED if traced == n and n else UNTRACED,
                         "why": "detects, does not prevent; web access is not blocked"},
        "cost": {"marker": (VACUOUS if local else SKIPPED if total_cost is None else
                            MEASURED if not spend.get("blind_calls") and not spend.get("unknown")
                            else UNTRACED),
                 "why": ("local model: no API cost by definition" if local else
                         f"source: {spend.get('source')}; blind_calls={spend.get('blind_calls')}")},
        "flips": {"marker": MEASURED if old_records else SKIPPED,
                  "why": "" if old_records else "no earlier record was supplied"},
        "failure_categories": {"marker": MEASURED if any(m != "manual-needed" for _, m in cats) else
                               (SKIPPED if not trials else UNTRACED),
                               "why": "deterministic and heuristic rules; manual-needed ones are listed apart"},
        "answer_hygiene": {"marker": MEASURED, "why": f"{passes_at_risk} passing answer(s) are long or "
                                                       "number-heavy and could have passed by accident"},
    }
    return {
        "cell": cell,
        "score": score.as_dict(),
        "markers": markers,
        "trials": [{"task": t.task_id, "run": t.run, "passed": t.passed, "contaminated": t.contaminated,
                    "error": (t.error or "")[:200] or None, "answer_chars": h.chars,
                    "answer_numbers": h.numbers, "answer_ok": h.ok, "cost_usd": t.cost_usd,
                    "latency_s": round(t.latency_s, 2), "tool_calls": t.tool_calls,
                    "traced": t.has_trace, "category": t.category.as_dict() if t.category else None,
                    "leak_findings": t.leak_findings}
                   for t, h in zip(trials, hygiene)],
        "flips": {name: flips(new_rates, old) for name, old in old_records.items()},
        "failures_by_category": [{"category": c, "method": m, "n": k} for (c, m), k in sorted(cats.items())],
        "infra_errors": dict(infra),
        "cost": {"total_usd": total_cost, "source": spend.get("source"),
                 "per_run_usd": (total_cost / n) if (total_cost is not None and n) else None,
                 "pass_at_1_per_dollar": (score.pass_at_1 / total_cost)
                 if (score.pass_at_1 is not None and total_cost) else None,
                 "trials_with_known_cost": len(cost_known), "blind_calls": spend.get("blind_calls"),
                 "groq_note": ("Groq spend is our own logs times the rate card; it cannot be cross-checked "
                               "against the provider" if model.startswith("groq/") else None)},
        "time": {"total_s": round(sum(t.latency_s for t in trials), 1),
                 "mean_s": round(sum(t.latency_s for t in trials) / n, 1) if n else None},
        "isolation_probe": probe,
    }


def _pct(x: Optional[float]) -> str:
    return "n/a" if x is None else f"{x * 100:.1f}%"


def render(report: dict[str, Any]) -> str:
    c, s = report["cell"], report["score"]
    L: list[str] = []
    L.append(f"# DAB cell {c['cell_id']}")
    L.append("")
    L.append(f"model `{c['model']}`; hints used **{s['labels']['hints_used']}**; tuned prompt "
             f"**{s['labels']['tuned_prompt']}**; {c['trials']} run(s) per query; "
             f"{'OFFICIAL protocol' if s['official'] else 'PARTIAL: not an official DAB result'}.")
    if s["not_official_because"]:
        L.append("")
        L.append("Not official because: " + "; ".join(s["not_official_because"]) + ".")
    L.append("")
    L.append(f"Commit `{c.get('commit')}`; attempt {c.get('attempt')}; isolation `{c.get('isolation')}`.")
    L.append("")
    L.append("## Score")
    L.append("")
    m = report["markers"]["score"]
    L.append(f"[{m['marker']}] {m['why']}")
    L.append("")
    lo_hi = s["pooled_wilson_95"]
    L.append(f"* pass@1 (mean over datasets of the mean per-query pass rate; a missing or contaminated "
             f"trial counts as a non-pass): **{_pct(s['pass_at_1'])}**")
    L.append(f"* same, leaving missing trials out of each query's denominator: {_pct(s['pass_at_1_excluding_missing'])}")
    L.append(f"* same, if contaminated trials had been counted as passes: {_pct(s['pass_at_1_if_contaminated_counted'])}")
    L.append(f"* pooled pass rate over {s['n_trials_present']} trials: {_pct(s['pooled_pass_rate'])}"
             + (f", Wilson 95% [{lo_hi[0]*100:.1f}%, {lo_hi[1]*100:.1f}%]" if lo_hi else "")
             + " (the interval is on the pooled trials, not on the dataset mean)")
    if s.get("outages"):
        w = s["pooled_wilson_95_excluding_outages"]
        L.append(f"* pooled, leaving out the {len(s['outages'])} outage trial(s): "
                 f"{_pct(s['pooled_pass_rate_excluding_outages'])}"
                 + (f", Wilson 95% [{w[0]*100:.1f}%, {w[1]*100:.1f}%]" if w else "")
                 + " (shown for diagnosis; the headline counts them as non-passes)")
    if s.get("n_timeouts"):
        L.append(f"* {s['n_timeouts']} trial(s) hit the harness time limit (a non-pass, not an outage)")
    L.append("")
    L.append("| dataset | pass@1 | passes / trials | Wilson 95% |")
    L.append("|---|---|---|---|")
    for name, d in sorted(s["datasets"].items()):
        w = d["wilson_95"]
        ci = "n/a" if not w else "%.0f%% to %.0f%%" % (w[0] * 100, w[1] * 100)
        L.append("| %s | %s | %d / %d | %s |" % (name, _pct(d["pass_at_1"]), d["n_passes"], d["n_trials"], ci))
    L.append("")
    L.append("## Per-trial table")
    L.append("")
    L.append("| task | run | pass | contaminated | error | answer chars | numbers | cost USD | s | category |")
    L.append("|---|---|---|---|---|---|---|---|---|---|")
    for t in report["trials"]:
        cat = t["category"]
        cost = "" if t["cost_usd"] is None else "%.4f" % t["cost_usd"]
        label = "" if not cat else cat["name"] + " (" + cat["method"] + ")"
        L.append("| %s | %s | %s | %s | %s | %s | %s | %s | %s | %s |" % (
            t["task"], t["run"], "yes" if t["passed"] else "no", "YES" if t["contaminated"] else "",
            (t["error"] or "")[:40], t["answer_chars"], t["answer_numbers"], cost, t["latency_s"], label))
    L.append("")
    L.append("## Flips against earlier runs")
    L.append("")
    fm = report["markers"]["flips"]
    L.append(f"[{fm['marker']}] {fm['why']}")
    for name, f in report["flips"].items():
        L.append(f"* vs `{name}`: {f['compared']} queries compared; flipped up {f['flip_up'] or 'none'}; "
                 f"flipped down {f['flip_down'] or 'none'}; unstable in this run {f['unstable_in_new'] or 'none'}")
    L.append("")
    L.append("## Failures by category")
    L.append("")
    fc = report["markers"]["failure_categories"]
    L.append(f"[{fc['marker']}] {fc['why']}")
    L.append("")
    L.append("| category | method | trials |")
    L.append("|---|---|---|")
    for row in report["failures_by_category"]:
        L.append(f"| {row['category']} | {row['method']} | {row['n']} |")
    L.append("")
    L.append("## Cost, time, infrastructure")
    L.append("")
    co, cm = report["cost"], report["markers"]["cost"]
    L.append(f"[{cm['marker']}] {cm['why']}")
    L.append(f"* total {('n/a' if co['total_usd'] is None else '$%.4f' % co['total_usd'])}; per run "
             f"{('n/a' if co['per_run_usd'] is None else '$%.4f' % co['per_run_usd'])}; pass@1 per dollar "
             f"{('n/a' if co['pass_at_1_per_dollar'] is None else '%.2f' % co['pass_at_1_per_dollar'])}")
    if co.get("groq_note"):
        L.append(f"* {co['groq_note']}")
    L.append(f"* time: {report['time']['total_s']} s total, {report['time']['mean_s']} s per trial")
    L.append(f"* infrastructure errors: {report['infra_errors'] or 'none'}")
    L.append("")
    L.append("## Integrity")
    L.append("")
    for key in ("traces", "leakage_scan", "answer_hygiene"):
        mk = report["markers"][key]
        L.append(f"* {key.replace('_', ' ')} [{mk['marker']}]: {mk['why']}")
    probe = report.get("isolation_probe")
    L.append(f"* isolation probe: {'not run' if not probe else ('verified' if probe.get('verified') else 'NOT verified: ' + '; '.join(probe.get('problems', [])))}")
    L.append("")
    return "\n".join(L) + "\n"


def combine(reports: list[dict[str, Any]]) -> str:
    """One table, one row per (hints, tuned) label: hints and no-hints are never pooled."""
    L = ["| cell | model | hints | tuned | pass@1 | official | marker |", "|---|---|---|---|---|---|---|"]
    for r in sorted(reports, key=lambda r: (r["score"]["labels"]["hints_used"], r["cell"]["cell_id"])):
        s = r["score"]
        L.append(f"| {r['cell']['cell_id']} | {r['cell']['model']} | {s['labels']['hints_used']} | "
                 f"{s['labels']['tuned_prompt']} | {_pct(s['pass_at_1'])} | "
                 f"{'yes' if s['official'] else 'no'} | {r['markers']['score']['marker']} |")
    return "\n".join(L) + "\n"


def redact_for_publication(record: dict[str, Any]) -> dict[str, Any]:
    """Strip validator reasons from a harness record. They quote the gold answer."""
    text = json.dumps(record)
    data = json.loads(text)

    def walk(x: Any) -> None:
        if isinstance(x, dict):
            if "validator_reason" in x:
                x["validator_reason"] = "<redacted: quotes the gold answer>"
            for v in x.values():
                walk(v)
        elif isinstance(x, list):
            for v in x:
                walk(v)
    walk(data)
    return data
