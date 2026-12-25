"""Command line for the DAB protocol runner.

    python -m benchmarks.dab_protocol budget-init  --budget B.json [--cap 50]
    python -m benchmarks.dab_protocol budget-status --budget B.json
    python -m benchmarks.dab_protocol select-subset [--size 12] [--seed N] [--tasks FILE]
    python -m benchmarks.dab_protocol probe  --dab-root R --ledger L [--provider groq]
    python -m benchmarks.dab_protocol run-cell --cell-id ID --model M --hints yes|no --tuned yes|no ...
    python -m benchmarks.dab_protocol ledger-verify --ledger L
    python -m benchmarks.dab_protocol combine CELL.json [CELL.json ...]

Exit codes: 0 ok; 2 bad arguments; 3 refused (budget, isolation, duplicate attempt);
4 STOP at the budget stop line (report and wait for the owner); 5 the cell ran but is void.
No command here reads a secrets file: keys come from the environment of the caller.
"""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from . import budget as budget_mod
from . import ledger as ledger_mod
from . import report as report_mod
from . import sandbox
from .cell import REPO_ROOT, CellSpec, expected_queries, run_cell
from .protocol import Labels
from .selector import DEFAULT_SEED, DEFAULT_SIZE, select_subset


def _yes_no(value: str) -> bool:
    v = value.strip().lower()
    if v in ("yes", "y", "true", "1"):
        return True
    if v in ("no", "n", "false", "0"):
        return False
    raise argparse.ArgumentTypeError("must be yes or no (there is no default: every score is labelled)")


def _build() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="benchmarks.dab_protocol", description=__doc__.splitlines()[0])
    sub = p.add_subparsers(dest="cmd", required=True)

    b = sub.add_parser("budget-init")
    b.add_argument("--budget", required=True, type=Path)
    b.add_argument("--cap", type=float, default=budget_mod.DEFAULT_CAP)
    b.add_argument("--allocate", action="append", metavar="PROVIDER=USD",
                   help="per-provider allocation (default groq=20, openrouter=20)")

    r = sub.add_parser("budget-rate", help="record a provider's price, read from the provider's own page")
    r.add_argument("--budget", required=True, type=Path)
    r.add_argument("--provider", required=True)
    r.add_argument("--model", required=True, help="the model id as the provider names it, e.g. openai/gpt-oss-120b")
    r.add_argument("--input", required=True, type=float, help="USD per 1M input tokens")
    r.add_argument("--output", required=True, type=float, help="USD per 1M output tokens")
    r.add_argument("--cached-input", type=float)
    r.add_argument("--checked-at", required=True, help="YYYY-MM-DD the page was read")
    r.add_argument("--source", required=True, help="the URL or document the price came from")

    s = sub.add_parser("budget-status")
    s.add_argument("--budget", required=True, type=Path)

    sel = sub.add_parser("select-subset")
    sel.add_argument("--dab-root", type=Path, help="list queries from this checkout (directory names only)")
    sel.add_argument("--tasks", type=Path, help="a file of task ids, one per line")
    sel.add_argument("--size", type=int, default=DEFAULT_SIZE)
    sel.add_argument("--seed", type=int, default=DEFAULT_SEED)

    pr = sub.add_parser("probe")
    pr.add_argument("--dab-root", required=True, type=Path)
    pr.add_argument("--ledger", required=True, type=Path)
    pr.add_argument("--provider", default="groq")

    rc = sub.add_parser("run-cell")
    rc.add_argument("--cell-id", required=True)
    rc.add_argument("--model", required=True, help="e.g. groq/openai/gpt-oss-120b")
    rc.add_argument("--hints", required=True, type=_yes_no, help="yes if db_description_withhint.txt is used")
    rc.add_argument("--tuned", required=True, type=_yes_no, help="yes if the prompt is tuned to DAB")
    rc.add_argument("--dab-root", required=True, type=Path)
    rc.add_argument("--out", required=True, type=Path)
    rc.add_argument("--budget", required=True, type=Path)
    rc.add_argument("--ledger", required=True, type=Path)
    rc.add_argument("--agent-cmd", required=True, help="the real agent command, e.g. 'PY scripts/avaloka_dab_agent.py'")
    rc.add_argument("--trials", type=int, default=5)
    rc.add_argument("--tasks", type=Path, help="file of task ids; default is all queries")
    rc.add_argument("--estimate-high-usd", type=float, required=True,
                    help="top of the cost band for this cell; required, there is no default")
    rc.add_argument("--ceiling-usd", type=float, default=5.0)
    rc.add_argument("--use-reserve", action="store_true")
    rc.add_argument("--rerun-reason")
    rc.add_argument("--retry-infra", action="store_true")
    rc.add_argument("--old-record", action="append", type=Path, default=[])
    rc.add_argument("--pricing-env", action="append", default=[], metavar="NAME=VALUE",
                    help="AVALOKA_DAB_* pricing variables for the agent (not secrets)")
    rc.add_argument("--isolation", choices=["required", "none-for-test"], default="required")

    lv = sub.add_parser("ledger-verify")
    lv.add_argument("--ledger", required=True, type=Path)

    cb = sub.add_parser("combine")
    cb.add_argument("cells", nargs="+", type=Path)
    return p


def main(argv: list[str] | None = None) -> int:
    args = _build().parse_args(argv)
    if args.cmd == "budget-init":
        alloc = dict(a.split("=", 1) for a in (args.allocate or [])) or None
        data = budget_mod.Budget(args.budget).init(
            cap=args.cap, allocations={k: float(v) for k, v in alloc.items()} if alloc else None)
        print(json.dumps({k: data[k] for k in ("cap_usd", "stop_usd")}))
        return 0
    if args.cmd == "budget-rate":
        budget_mod.Budget(args.budget).set_rate(
            args.provider, args.model, input_usd_per_mtok=args.input, output_usd_per_mtok=args.output,
            cached_input_usd_per_mtok=args.cached_input, checked_at=args.checked_at, source=args.source)
        print("rate recorded")
        return 0
    if args.cmd == "budget-status":
        print(json.dumps(budget_mod.Budget(args.budget).status(), indent=2))
        return 0
    if args.cmd == "select-subset":
        if args.tasks:
            ids = [l.strip() for l in args.tasks.read_text().splitlines() if l.strip()]
        elif args.dab_root:
            ids = [f"dab:{d}:{q}" for d, qs in expected_queries(args.dab_root).items() for q in qs]
        else:
            print("give --dab-root or --tasks", file=sys.stderr)
            return 2
        print("\n".join(select_subset(ids, args.size, args.seed)))
        return 0
    if args.cmd == "ledger-verify":
        problems = ledger_mod.verify(args.ledger)
        print("ledger intact" if not problems else "LEDGER PROBLEMS:\n  " + "\n  ".join(problems))
        return 0 if not problems else 3
    if args.cmd == "probe":
        led = ledger_mod.RunLedger(args.ledger)
        led.path.touch()
        out = args.ledger.parent / "probe"
        prot = sandbox.Protected(args.dab_root, deny_dirs=[REPO_ROOT / ".git", REPO_ROOT / "benchmarks" / "results",
                                                           REPO_ROOT / "docs" / "benchmarks"],
                                 deny_files=[args.ledger, args.ledger.with_name(args.ledger.name + ".head")])
        rep = sandbox.probe_isolation(protected=prot, control_file=REPO_ROOT / "benchmarks" / "dab_protocol" / "__init__.py",
                                      ledger_path=args.ledger, provider=args.provider, scratch=out)
        print(json.dumps(rep.as_dict(), indent=2))
        return 0 if rep.verified else 3
    if args.cmd == "combine":
        reports = [json.loads(p.read_text()) for p in args.cells]
        print(report_mod.combine(reports))
        return 0
    # run-cell
    ids = [l.strip() for l in args.tasks.read_text().splitlines() if l.strip()] if args.tasks else None
    spec = CellSpec(
        cell_id=args.cell_id, model=args.model, labels=Labels(args.hints, args.tuned), dab_root=args.dab_root,
        out_dir=args.out, real_agent_cmd=args.agent_cmd, trials=args.trials, task_ids=ids,
        estimate_high_usd=args.estimate_high_usd, ceiling_usd=args.ceiling_usd,
        pricing_env=dict(kv.split("=", 1) for kv in args.pricing_env), isolation=args.isolation,
        use_reserve=args.use_reserve, rerun_reason=args.rerun_reason, retry_infra=args.retry_infra,
        old_records=args.old_record)
    res = run_cell(spec, budget=budget_mod.Budget(args.budget), ledger=ledger_mod.RunLedger(args.ledger))
    print(f"{res.status}: {res.reason}".strip())
    if res.report_path:
        print(f"report: {res.report_path}")
    if res.status == "refused":
        return 4 if (res.decision and res.decision.stop_and_report) else 3
    return 5 if res.status in ("void", "failed") else 0


if __name__ == "__main__":
    raise SystemExit(main())
