"""Run the Avaloka benchmark from the command line.

    python -m avaloka.benchmark run                      # synthetic tasks
    python -m avaloka.benchmark run --kaggle             # + downloaded Kaggle datasets
    python -m avaloka.benchmark run --family data_science
    python -m avaloka.benchmark run --out ./bench --json scorecard.json
    python -m avaloka.benchmark run --html scorecard.html
    python -m avaloka.benchmark run --edgar              # + one real SEC filing
    python -m avaloka.benchmark serve --port 8765        # look at it in a browser

Hermetic by default: with every provider key unset, ``run`` calls no network
and no model. ``--kaggle`` and ``--edgar`` are the only flags that reach out.
"""

from __future__ import annotations

import argparse
import json
import sys
import tempfile
from pathlib import Path

from avaloka.benchmark.known_defects import KNOWN_DEFECTS, gate
from avaloka.benchmark.runner import BenchmarkRunner
from avaloka.benchmark.spec import Scorecard
from avaloka.benchmark.suite import all_tasks


def _print_scorecard(card: Scorecard) -> None:
    print("\n" + "=" * 72)
    print(f"Avaloka benchmark — {len(card.results)} runs, "
          f"{sum(1 for r in card.results if r.passed)} passed")
    print("=" * 72)
    for r in card.results:
        mark = ("PASS" if r.passed else "SKIP" if r.error and "unavailable" in r.error
                else "KNOWN" if r.task in KNOWN_DEFECTS else "FAIL")
        print(f"  [{mark}] {r.task:38s} {r.source_scheme:14s} "
              f"score={r.score:5.2f}  ({r.duration_s:5.1f}s)")
        if not r.passed:
            for c in r.checks:
                if not c.passed:
                    tag = "[guard] " if c.category == "guard" else ""
                    print(f"        ✗ {tag}{c.name}: {c.detail}")
            if r.task in KNOWN_DEFECTS:
                print(f"        known defect: {KNOWN_DEFECTS[r.task]}")
            if r.error and "unavailable" not in r.error:
                print(f"        ! {r.error.strip().splitlines()[-1]}")
    print("-" * 72)
    for fam, score in card.by_family().items():
        print(f"  {fam:20s} {score:5.2f}")
    print(f"  {'OVERALL':20s} {card.overall_score:5.2f}")
    # Never one undifferentiated "N passed": a guard is green the day it is
    # written, so it is not evidence that an assertion holds.
    print("-" * 72)
    counts = card.by_category()
    for cat, label, verb in (("assertion", "assertions", "passed"), ("guard", "guards", "held")):
        got = f"{counts[cat]['passed']}/{counts[cat]['total']}"
        print(f"  {label:20s} {got:>7s} {verb}")
    print("=" * 72)


def _build_known_answer(args) -> dict:
    """Run the known-answer family. Hermetic unless --live; never both a key and the fake."""
    from avaloka.benchmark.known_answer import report as ka_report
    from avaloka.benchmark.known_answer import runner as ka_runner
    from avaloka.benchmark.known_answer import select
    from avaloka.benchmark.known_answer.scorecard import to_task_result

    if args.adapter != "fake" and not args.live:
        print("known_answer: --adapter analyze/model/dataquery calls the product or a model; "
              "pass --live to say so. Without it only the hermetic fake runs.", file=sys.stderr)
        raise SystemExit(2)
    if args.adapter in ("model", "dataquery") and not args.model:
        print(f"known_answer: --adapter {args.adapter} needs --model <provider>/<id>", file=sys.stderr)
        raise SystemExit(2)
    if args.runs < 1:
        print("known_answer: --runs must be at least 1", file=sys.stderr)
        raise SystemExit(2)
    if args.adapter == "fake":
        from avaloka.benchmark.known_answer.fake_model import BEHAVIOURS, FakeAnswerFn
        if args.fake not in BEHAVIOURS:
            print(f"known_answer: --fake must be one of {BEHAVIOURS}", file=sys.stderr)
            raise SystemExit(2)
        fn, model_id, temperature = FakeAnswerFn(args.fake), f"fake:{args.fake}", None
    elif args.adapter == "analyze":
        from avaloka.benchmark.known_answer.adapters import AnalyzeMissionAnswerFn
        fn = AnalyzeMissionAnswerFn()
        model_id, temperature = fn.model_id, None
    else:
        log, guard = _spend_controls(args)
        if args.adapter == "model":
            from avaloka.benchmark.known_answer.adapters import ModelAloneAnswerFn
            fn = ModelAloneAnswerFn(args.model, log=log, guard=guard)
        else:
            from avaloka.benchmark.known_answer.dataquery import DataQueryAnswerFn
            fn = DataQueryAnswerFn(args.model, log=log, guard=guard)
        model_id, temperature = args.model, fn.temperature
    outcomes = ka_runner.run_suite(fn, args.runs, select(args.case))
    summary = ka_report.summarise(outcomes)
    document = ka_report.as_dict(outcomes, adapter=args.adapter, model_id=model_id,
                                 n_runs=args.runs, temperature=temperature, live=args.live)
    if args.adapter in ("model", "dataquery"):
        document["spend_log"] = str(log.path)
        document["spend_logged_usd"] = log.total_usd()
    return {"outcomes": outcomes, "summary": summary, "document": document,
            "results": [to_task_result(o, args.adapter) for o in outcomes]}


def _spend_controls(args):
    """The spend log and, for a paid provider, the guard. A refusal here is before any call."""
    import tempfile
    from pathlib import Path
    from avaloka.benchmark.known_answer.metering import LOCAL, SpendGuard, SpendLog, SpendRefused, split_model
    try:
        provider, _ = split_model(args.model)
    except ValueError as exc:
        print(f"known_answer: {exc}", file=sys.stderr)
        raise SystemExit(2)
    if provider == LOCAL:
        path = args.spend_log or str(Path(args.json).with_suffix(".spend.jsonl") if args.json
                                     else Path(tempfile.mkdtemp(prefix="ka-spend-")) / "spend.jsonl")
        print(f"known_answer: local model, cost 0; spend log {path}", file=sys.stderr)
        return SpendLog(path), None
    if not args.spend_log:
        print(f"known_answer: {args.model} is a paid model: --spend-log <file> is required", file=sys.stderr)
        raise SystemExit(2)
    try:
        guard = SpendGuard.preflight(args.model, args.budget)
    except SpendRefused as exc:
        print(f"known_answer: REFUSED: {exc}", file=sys.stderr)
        raise SystemExit(2)
    return SpendLog(args.spend_log), guard


def _print_known_answer(known: dict) -> None:
    from avaloka.benchmark.known_answer import report as ka_report
    doc = known["document"]
    print(f"\nKnown-answer suite (graded on the final answer only); adapter: {doc['adapter']}, "
          f"model: {doc['model_id']}")
    print(ka_report.render_table(known["outcomes"], known["summary"]))
    print("-" * 72)
    print(ka_report.render_headline(known["summary"]))
    print("=" * 72)


def _print_gate(verdict, *, strict: bool) -> None:
    """Say why the exit code is what it is, so a green run is never mistaken
    for a run in which everything passed."""
    print(f"  known defects failing  {len(verdict.known_failing):>3d}  "
          "(declared in avaloka/benchmark/known_defects.py; still counted as failures above)")
    print(f"  new failures           {len(verdict.new_failures):>3d}")
    for label in verdict.new_failures:
        print(f"        ✗ {label}")
    print(f"  listed but passing     {len(verdict.listed_but_passing):>3d}")
    for label in verdict.listed_but_passing:
        print(f"        ✗ {label} passes: remove it from KNOWN_DEFECTS")
    failed = (verdict.new_failures or verdict.known_failing) if strict else not verdict.ok
    print(f"  exit {1 if failed else 0}{' (--strict: any failure)' if strict else ''}")
    print("=" * 72)


def main() -> None:
    parser = argparse.ArgumentParser(prog="avaloka.benchmark")
    sub = parser.add_subparsers(dest="cmd", required=True)
    run = sub.add_parser("run", help="Run the benchmark suite.")
    run.add_argument("--kaggle", action="store_true", help="Include Kaggle-dataset tasks.")
    run.add_argument("--edgar", action="store_true",
                     help="Include the real SEC EDGAR filing task (network; "
                          "needs AVALOKA_EDGAR_USER_AGENT).")
    run.add_argument("--family", choices=["data_engineering", "data_science",
                                          "format_comprehension", "conversational_scorers",
                                          "conversational_product", "known_answer"],
                     help="Only run one family. known_answer is not part of the default "
                          "scorecard: ask for it by name.")
    run.add_argument("--runs", type=int, default=10,
                     help="known_answer: runs per case (default 10).")
    run.add_argument("--case", action="append",
                     help="known_answer: only this case id (repeatable), e.g. --case D03.")
    run.add_argument("--adapter", choices=["fake", "analyze", "model", "dataquery"],
                     default="fake",
                     help="known_answer: who answers. fake (default) is hermetic; analyze runs "
                          "the product's deterministic analysis mission; model is the model alone; "
                          "dataquery is the product's data agent with tools over the tables. "
                          "All but fake need --live. State the adapter with any score.")
    run.add_argument("--fake", default="correct",
                     help="known_answer, fake adapter: the scripted behaviour "
                          "(correct, wrong_stable, wrong_random, jitter, no_flag, flag).")
    run.add_argument("--model", default=None,
                     help="known_answer --adapter model/dataquery: <provider>/<model>, provider one "
                          "of ollama, groq, openrouter (never anthropic).")
    run.add_argument("--budget", default=None,
                     help="known_answer, paid providers: the budget.json of the DAB protocol "
                          "runner; every call is authorised against it and recorded in it.")
    run.add_argument("--spend-log", default=None,
                     help="known_answer, model/dataquery: append one JSON line per live call here "
                          "(required for a paid provider).")
    run.add_argument("--out", default=None, help="Artifacts directory (default: a temp dir).")
    run.add_argument("--json", default=None, help="Write the scorecard JSON here.")
    run.add_argument("--html", default=None,
                     help="Write a self-contained HTML scorecard here.")
    run.add_argument("--live", action="store_true",
                     help="Run the conversational families against a real provider "
                          "(local model first, then Groq; never Anthropic). Without it "
                          "the product family replays its recorded cassette.")
    run.add_argument("--quiet", action="store_true", help="Suppress per-task progress.")
    run.add_argument("--strict", action="store_true",
                     help="Exit 1 on any failed run, including the known defects "
                          "declared in avaloka/benchmark/known_defects.py.")

    srv = sub.add_parser("serve", help="Serve an HTML scorecard on localhost.")
    srv.add_argument("--scorecard", default="scorecard.json",
                     help="The scorecard JSON (or .html) to serve.")
    srv.add_argument("--port", type=int, default=8765, help="Port (default 8765).")
    args = parser.parse_args()

    if args.cmd == "serve":
        from avaloka.benchmark.serve import serve
        serve(Path(args.scorecard), port=args.port)
        return

    tasks = all_tasks(include_kaggle=args.kaggle, include_edgar=args.edgar)
    if args.family:
        tasks = [t for t in tasks if t.family == args.family]

    known = None
    if args.family == "known_answer":
        known = _build_known_answer(args)          # exits 2 on a bad combination

    base = Path(args.out) if args.out else Path(tempfile.mkdtemp(prefix="avaloka-bench-"))
    runner = BenchmarkRunner(base, verbose=not args.quiet, edgar=args.edgar)
    print(f"Running {len(tasks)} tasks → {base}")
    card = runner.run(tasks)

    # The conversational families are scored lines in the same scorecard rather
    # than a separate pytest-only pass/fail, which is what made conversational
    # quality invisible here. Both come from one call: the measurement check
    # (a conversational_scorers task) reads the product run.
    if known is not None:
        for result in known["results"]:
            card.add(result)

    if args.family in (None, "conversational_scorers", "conversational_product"):
        from avaloka.benchmark.conversational import conversational_results
        for result in conversational_results(live=args.live):
            if args.family in (None, result.family):
                card.add(result)

    _print_scorecard(card)
    if known is not None:
        _print_known_answer(known)
    verdict = gate(card.results)
    _print_gate(verdict, strict=args.strict)

    if args.json:
        document = card.as_dict()
        document["gate"] = {**verdict.as_dict(), "strict": args.strict}
        if known is not None:
            document["known_answer"] = known["document"]
        Path(args.json).write_text(json.dumps(document, indent=2))
        print(f"\nScorecard written to {args.json}")
    if args.html:
        from avaloka.benchmark.report import write_html
        write_html(card.as_dict(), Path(args.html))
        print(f"HTML scorecard written to {args.html}")

    # Non-zero exit on a failure that is not a declared known defect, or on a
    # declared one that now passes (strict, as xfail is); --strict: on any.
    if args.strict:
        raise SystemExit(1 if verdict.new_failures or verdict.known_failing else 0)
    raise SystemExit(0 if verdict.ok else 1)


if __name__ == "__main__":
    main()
