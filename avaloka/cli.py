"""The Avaloka CLI — a scriptable acquisition surface, in Avaloka's voice.

    avaloka chat                                   # talk to Avaloka
    avaloka analyze data.csv --goal "..."          # full or sampled live analysis
    avaloka train   data.csv --target y --deployable
    avaloka batch   data.parquet --goal "..."      # full analysis as a Ray swarm
    avaloka deploy  ./model --target kubernetes --approve
    avaloka infer   ./model --target kubernetes --apply   # MLflow -> docker -> k8s REST

Avaloka is a young, sharp data scientist: she sizes the job, reads the data
almost at a glance, clones herself across the work and converges the answer back
to you. Local execution is free and keeps your data on your machine.
"""

from __future__ import annotations

from pathlib import Path
import json
import uuid

import typer
from rich.console import Console
from rich.panel import Panel
from rich.table import Table
from rich.text import Text

from avaloka import workload
from avaloka.deploy import LEVELS, plan_deployment
from avaloka.mission.budget import Budget, BudgetExceeded
from avaloka.mission.context import ExecutionMode, MissionContext, MissionKind
from avaloka.mission.economics import MANUAL_EFFORT_CAVEAT
from avaloka.missions import (MissionResult, analyze_fireflies, run_analyze,
                              run_train, train_fireflies)
from avaloka.persona import Avaloka
from avaloka.swarm import SwarmNarrator, make_progress
from avaloka.version import __version__

app = typer.Typer(
    add_completion=False,
    no_args_is_help=True,
    help=(
        "Avaloka — an AI data scientist for your terminal.\n\n"
        "Point it at a file and ask a question:\n\n"
        "  avaloka analyze sales.csv --goal \"why did revenue drop in Q3?\"\n"
        "  avaloka train   sales.csv --target churned\n"
        "  avaloka chat    sales.csv\n\n"
        "Reads CSV, TSV, Parquet and Excel. Runs locally by default — your data "
        "stays on your machine. Every run writes a bundle you can open, rerun "
        "and hand to someone else."
    ),
)
console = Console()


def _version_callback(value: bool) -> None:
    if value:
        console.print(__version__)
        raise typer.Exit()


@app.callback()
def _main(
    version: bool = typer.Option(
        False, "--version", "-V", callback=_version_callback, is_eager=True,
        help="Print the Avaloka version and exit.",
    ),
) -> None:
    """Avaloka CLI entry point."""


# --------------------------------------------------------------------------
# Failing usefully.
#
# Every traceback the CLI prints is a bug report aimed at the wrong person.
# The user mistyped a column name or pointed at a directory; they need the
# name of the problem and the next thing to try, not a pandas stack frame.
# --------------------------------------------------------------------------

#: Metrics the training mission knows how to optimise. Kept next to the check
#: that uses it so a new metric cannot be added without appearing in the error.
VALID_METRICS = ("roc_auc", "f1", "f1_macro", "accuracy", "r2", "rmse", "mae")


def _die(problem: str, *, fix: str | None = None, code: int = 1) -> "typer.Exit":
    console.print(f"[red]{problem}[/red]")
    if fix:
        console.print(f"[dim]{fix}[/dim]")
    return typer.Exit(code=code)


def _did_you_mean(value: str, options: list[str], n: int = 3) -> list[str]:
    """Closest spellings, for the overwhelmingly common typo case."""
    import difflib

    lowered = {o.lower(): o for o in options}
    hit = difflib.get_close_matches(value.lower(), list(lowered), n=n, cutoff=0.6)
    return [lowered[h] for h in hit]


def _columns_of(path: str) -> list[tuple[str, str]]:
    try:
        from avaloka.io.loader import load_dataset

        frame = load_dataset(path).frame
        return [(str(name), str(dtype).lower()) for name, dtype in frame.dtypes.items()]
    except Exception:
        return []


def _check_target(data: str, target: str) -> None:
    """Fail before the mission starts, not inside pandas five agents later."""
    columns = [name for name, _dtype in _columns_of(data)]
    if not columns or target in columns:
        return
    suggestions = _did_you_mean(target, columns)
    fix = f"Did you mean: {', '.join(suggestions)}?" if suggestions else None
    shown = ", ".join(columns[:12]) + ("…" if len(columns) > 12 else "")
    raise _die(
        f"There is no column named {target!r} in this dataset.",
        fix=f"{fix + chr(10) if fix else ''}Columns available: {shown}",
    )


def _check_metric(metric: str | None) -> None:
    if metric is None or metric in VALID_METRICS:
        return
    suggestions = _did_you_mean(metric, list(VALID_METRICS))
    fix = f"Did you mean: {', '.join(suggestions)}?" if suggestions else None
    raise _die(
        f"{metric!r} is not a metric I know how to optimise.",
        fix=f"{fix + chr(10) if fix else ''}Choose one of: {', '.join(VALID_METRICS)}",
    )


def _from_catalog(data: str) -> str:
    """``my.<name>`` / ``analysis:<id>`` -> the file the local catalog recorded for it."""
    from avaloka.catalog import local as catalog_local
    try:
        _binding, path = catalog_local.resolve_reference(data)
    except RuntimeError as exc:
        raise _die(f"I couldn't use {data}: {exc}", fix="avaloka catalog list")
    return str(path)


def _register_source(local_path: str, wl, resolved) -> None:
    """Record the analysed file in the local catalog, best-effort (avaloka/catalog/local.py)."""
    if getattr(resolved, "kind", None) != "file":
        return
    try:
        from avaloka.catalog import local as catalog_local
        if not catalog_local.enabled():
            return
        catalog_local.register_local_file(
            local_path, columns=_columns_of(local_path),
            row_count=getattr(wl, "n_rows", None), row_count_estimated=bool(getattr(wl, "estimated", False)))
    except Exception:  # noqa: BLE001  (the catalog never fails an analysis)
        pass


def _load_or_die(data: str):
    """Resolve a dataset, turning every known failure into a usable sentence.

    ``my.<name>``, ``my.<name>@<version>`` and ``analysis:<id>`` are catalog
    references: the file the local catalog recorded is what gets analysed."""
    from avaloka.io import SourceError
    from avaloka.io.loader import UnusableDataset
    from avaloka.catalog import local as catalog_local

    if catalog_local.is_reference(data):
        data = _from_catalog(data)
    try:
        local_path, wl, resolved = _resolve(data)
        _register_source(local_path, wl, resolved)
        return local_path, wl, resolved
    except (FileNotFoundError, SourceError) as exc:
        raise _die(
            f"I can't reach that dataset: {exc}",
            fix="Check the path, or pass a CSV, TSV, Parquet or Excel file.",
        )
    except UnusableDataset as exc:
        raise _die(f"I read {data}, but it isn't something I can analyse.", fix=str(exc))
    except IsADirectoryError:
        raise _die(
            f"{data} is a directory, not a dataset.",
            fix="Point me at a single CSV, TSV, Parquet or Excel file inside it, or at a "
                "directory of part files (.parquet, .csv, .json, .jsonl, .xml, .orc or .avro).",
        )
    except PermissionError as exc:
        raise _die(f"I'm not allowed to read that file: {exc}")
    except UnicodeDecodeError:
        raise _die(
            f"{data} isn't text I can decode.",
            fix="It may be binary or in an unusual encoding — re-export it as UTF-8 CSV.",
        )
    except Exception as exc:
        # Parser errors carry the useful detail (line number, field counts) in
        # their message; the traceback around it adds nothing for the user.
        raise _die(
            f"I couldn't read {data}: {type(exc).__name__}: {exc}",
            fix="If the file has ragged rows or an unusual delimiter, fix the export "
                "and try again. Run with AVALOKA_TRACEBACK=1 to see the full trace.",
        )


def _prepare_output(output: Path) -> Path:
    """Fail on an unwritable destination before doing the work, not after."""
    out = output.expanduser()
    try:
        out.mkdir(parents=True, exist_ok=True)
        probe = out / ".avaloka-write-test"
        probe.touch()
        probe.unlink()
    except OSError as exc:
        raise _die(
            f"I can't write results to {out}: {exc.strerror or exc}",
            fix="Pick a different --output directory.",
        )
    return out


def _mode(local: bool, execution: str | None) -> ExecutionMode:
    if local or not execution:
        return ExecutionMode.LOCAL
    try:
        return ExecutionMode(execution)
    except ValueError:
        return ExecutionMode.LOCAL


_LLM_HELP = ("Let Avaloka phrase things with a model: a local Ollama, Groq, OpenRouter, "
             "OpenAI or Anthropic, whichever --llm-provider names or is configured first "
             "(local first). Without it nothing leaves your machine.")
_LLM_PROVIDER_HELP = ("local|groq|openrouter|openai|anthropic (env AVALOKA_LLM_PROVIDER). "
                      "Implies --llm.")
_LLM_MODEL_HELP = ("Model id for the provider (env AVALOKA_LLM_MODEL); default gemma4:e4b "
                   "locally, openai/gpt-oss-120b on Groq and OpenRouter.")


def _llm_flag(help: str = _LLM_HELP):
    return typer.Option(False, "--llm", help=help)


def _llm_provider_opt():
    return typer.Option(None, "--llm-provider", help=_LLM_PROVIDER_HELP)


def _llm_model_opt():
    return typer.Option(None, "--llm-model", help=_LLM_MODEL_HELP)


def _llm_notice(line: str) -> None:
    # One line, always visible: which model is in use, or why none is.
    console.print(Text(line, style="yellow" if line.startswith("LLM error") else "dim"))


def _avaloka(quiet: bool, llm: bool, provider: str | None = None,
             model: str | None = None) -> Avaloka | None:
    if quiet:
        return None
    return Avaloka(llm=llm or bool(provider), provider=provider, model=model, notify=_llm_notice)


def _resolve(data: str):
    """Resolve any source URI (path, database, cloud object store) to a local file.

    Returns ``(local_path, workload_plan, resolved)`` so every command can size
    and analyse a dataset regardless of where it physically lives.
    """
    from avaloka.io import materialize
    resolved = materialize(data)
    local = str(resolved.local_path)
    return local, workload.route(local), resolved


def _plain_progress():
    def fn(event: str, message: str) -> None:
        if event == "start":
            console.print(f"  [dim]·[/dim] firefly [cyan]{message}[/cyan] activating…")
        else:
            console.print(f"  [green]✓[/green] {message}")
    return fn


def _print_economics(result: MissionResult) -> None:
    econ = result.economics
    table = Table(title="Mission economics", show_header=False, box=None, pad_edge=False)
    table.add_column(style="dim")
    table.add_column(justify="right", style="bold")
    for label, value in econ.rows():
        table.add_row(label, value)
    console.print(Panel(table, border_style="green", expand=False))


def _print_fireflies(result: MissionResult) -> None:
    t = Table(title="Avaloka clones activated (manual minutes are a heuristic estimate)")
    t.add_column("Clone / firefly", style="cyan")
    t.add_column("Replaces")
    t.add_column("Manual min (est.)", justify="right")
    t.add_column("Cost $", justify="right")
    for u in result.context.ledger.units:
        t.add_row(u.firefly, u.human_role, f"{u.manual_minutes:.0f}",
                  f"{u.compute_cost_usd + u.model_cost_usd:.4f}")
    console.print(t)


def _print_answer(result: MissionResult) -> None:
    """What the mission concluded, in the terminal, before the accounting.

    The bundle always held these; the console did not, so a run ended on an
    economic multiplier and a bare verdict with no statement of what was found.
    """
    bb = result.context.blackboard
    findings = bb.get("findings") or []
    if findings:
        console.print()
        console.print("[bold]What I found[/bold]")
        for item in findings:
            console.print(f"  • {item}")

    limitations = bb.get("limitations") or []
    if limitations:
        console.print()
        console.print("[bold]What to be careful about[/bold]")
        for item in limitations:
            console.print(f"  [yellow]•[/yellow] {item}")


def _print_verdict(result: MissionResult) -> None:
    """The verdict plus the checks that produced it — never the word alone."""
    v = result.summary.get("verdict")
    if not v:
        return
    lvl = result.summary.get("max_safe_deployment_level")
    colour = {"pass": "green", "warn": "yellow", "fail": "red"}.get(v, "white")
    extra = f"; max safe deployment level [bold]{lvl}/4[/bold]" if lvl else ""
    console.print()
    console.print(f"Validation verdict: [{colour}]{v.upper()}[/{colour}]{extra}")

    checks = (result.context.blackboard.get("validation") or {}).get("checks") or []
    for check in checks:
        if check.get("status") in ("warn", "fail"):
            mark = "[red]✗[/red]" if check["status"] == "fail" else "[yellow]![/yellow]"
            console.print(f"  {mark} {check.get('name')}: {check.get('detail')}")


def _print_next_steps(result: MissionResult) -> None:
    """The bundle, and the three commands that open it.

    These lines are meant to be copied and run, so they must not be word-
    wrapped: an output directory long enough to exceed the terminal width had
    ``executive_report.html`` broken across two lines, which is a path the user
    then cannot paste. ``soft_wrap`` leaves the text intact and lets the
    terminal reflow it, which keeps the copy correct at any width.
    """
    out = result.summary["output_dir"]
    console.print()
    console.print(f"[bold green]Deliverables →[/bold green] {out}", soft_wrap=True)
    console.print(f"  [dim]open {out}/executive_report.html[/dim]   the decision summary",
                  soft_wrap=True)
    console.print(f"  [dim]cat  {out}/README.md[/dim]               findings and limitations",
                  soft_wrap=True)
    declined = result.context.blackboard.get("script_declines_to_reread")
    if declined:
        # analysis.py stops with a message for this source; do not offer it as
        # a way to reproduce the run.
        console.print(f"  [dim]{out}/transformed_dataset.parquet[/dim]   the prepared data "
                      f"(analysis.py does not re-read {declined})", soft_wrap=True)
    else:
        console.print(f"  [dim]python {out}/analysis.py[/dim]           reproduce this run",
                      soft_wrap=True)


def _finish(result: MissionResult, ava: Avaloka | None) -> None:
    _print_answer(result)
    _print_verdict(result)
    console.print()
    _print_fireflies(result)
    console.print()
    _print_economics(result)
    _print_next_steps(result)
    if ava is not None:
        console.print(ava.converge(result.summary))


def _run_mission(ctx: MissionContext, fireflies: list[type], run_fn, ava: Avaloka | None,
                 wl: "workload.WorkloadPlan", quiet: bool) -> MissionResult:
    """Shared persona+swarm wrapper around a mission run."""
    if ava is not None:
        ctx.blackboard["llm_requested"] = dict(ava.llm_requested)
        console.print(ava.first_glance({"n_rows": wl.n_rows, "n_cols": "several",
                                        "estimated": wl.estimated})
                      if wl.n_rows else ava.greet())
        narrator = SwarmNarrator(console.print, voice=ava)
        narrator.announce(len(fireflies))
        on_progress = make_progress(narrator)
    else:
        narrator = None
        on_progress = _plain_progress()

    result = run_fn(ctx, on_progress)

    if narrator is not None:
        narrator.converge(ctx.ledger)
    # Real, magical-but-measured observations, surfaced after the swarm returns.
    profile = ctx.blackboard.get("profile")
    if ava is not None and profile:
        console.print()
        console.print(ava.say("Here's what jumped out at me:"))
        for line in ava.observe(profile):
            console.print("  " + line)
    _finish(result, ava)
    if wl.recommend_batch and ctx.kind == MissionKind.ANALYZE:
        console.print(Panel(
            f"[bold]Full-dataset option[/bold]\n{_full_dataset_scope(ctx, wl)}, run it as a Ray swarm:\n"
            f"  [cyan]avaloka batch {ctx.data_source} --goal \"{ctx.goal}\"[/cyan]",
            border_style="magenta", expand=False))
    return result


def _full_dataset_scope(ctx: MissionContext, wl: "workload.WorkloadPlan") -> str:
    """What the full pass would cover, on a true basis.

    The reader's count when it has one (the Data Scout's profile, which for
    a workbook is the analysed sheet's rows, named, with the sheets left
    out); the planner's byte-extrapolated figure only as an estimate. An
    online_retail workbook was offered "the exact answer over all 181,115
    rows" when its sheet held 541,910 and the workbook 1,067,371.
    """
    dataset = (ctx.blackboard.get("profile") or {}).get("dataset") or {}
    counted = dataset.get("n_rows")
    if counted is None:
        return ("This was the sampled live read. For the exact answer over every row "
                f"({workload.rows_phrase(wl.n_rows, wl.estimated)})")
    sheets = (dataset.get("structure") or {}).get("sheets") or {}
    sheet = sheets.get("analysed")
    if sheet is None:
        return f"This was the sampled live read. For the exact answer over all {int(counted):,} rows"
    others = list(sheets.get("others") or [])
    left = (f" ({len(others)} other sheet{'s' if len(others) != 1 else ''} not analysed: "
            + ", ".join(f"'{o.get('name')}' with {int(o.get('rows') or 0):,} rows" for o in others)
            + ")") if others else ""
    return (f"This was the sampled live read of sheet '{sheet}'{left}. For the exact answer "
            f"over all {int(counted):,} rows of sheet '{sheet}'")


# --------------------------------------------------------------------------
@app.command()
def analyze(
    data: str = typer.Argument(..., help="Path to a CSV or Parquet dataset, or a catalog reference "
                                         "(my.<name>, my.<name>@<version>, analysis:<id>)."),
    goal: str = typer.Option(..., "--goal", "-g", help="The decision this analysis must inform."),
    budget: float | None = typer.Option(None, "--budget", "-b", help="Hard cost ceiling (USD)."),
    output: Path | None = typer.Option(None, "--output", "-o",
                                       help="Output directory (default: a unique folder under ./avaloka-analysis)."),
    local: bool = typer.Option(True, "--local/--managed"),
    execution: str | None = typer.Option(None, "--execution", help="local|byoc|managed."),
    tier: str = typer.Option("community", "--tier"),
    hourly_rate: float = typer.Option(80.0, "--hourly-rate"),
    quiet: bool = typer.Option(False, "--quiet", help="Suppress Avaloka's voice (machine output only)."),
    llm: bool = _llm_flag(),
    llm_provider: str | None = _llm_provider_opt(),
    llm_model: str | None = _llm_model_opt(),
):
    """Turn a dataset and a question into a defensible analysis bundle."""
    output = _prepare_output(output or Path("./avaloka-analysis") / uuid.uuid4().hex[:12])
    data, wl, _resolved = _load_or_die(data)

    ava = _avaloka(quiet, llm, llm_provider, llm_model)
    if ava is not None:
        console.print(ava.greet())
        console.print(ava.workload_read(wl))
    else:
        console.print(Panel(f"[bold]Avaloka Analyze[/bold] · {goal}\n[dim]workload:[/dim] "
                            f"{wl.lane.value} ({workload.rows_phrase(wl.n_rows, wl.estimated)})",
                            border_style="cyan"))

    ctx = MissionContext(
        kind=MissionKind.ANALYZE, goal=goal, data_source=data, output_dir=output,
        budget=Budget(limit_usd=budget), execution_mode=_mode(local, execution), tier=tier,
        loaded_hourly_rate=hourly_rate)
    ctx.blackboard["workload"] = wl.as_dict()
    # Where the data really came from: the mission only sees the local copy.
    ctx.blackboard["resolved_source"] = _resolved.as_dict()
    ctx.blackboard["source_statistics"] = _resolved.detail.get("statistics", {})
    # A database source's catalogue and statistics (no row values), size-capped:
    # the connector contract's planner_metadata(), recorded with the plan.
    ctx.blackboard["planner_metadata"] = _resolved.detail.get("planner_metadata", {})

    try:
        _run_mission(ctx, analyze_fireflies(), run_analyze, ava, wl, quiet)
    except BudgetExceeded as exc:
        console.print(f"[red]Budget exceeded:[/red] {exc}")
        raise typer.Exit(code=2)


@app.command()
def train(
    data: str = typer.Argument(..., help="Path to a CSV or Parquet dataset."),
    target: str = typer.Option(..., "--target", "-t", help="Target column to predict."),
    metric: str | None = typer.Option(None, "--metric", "-m", help="roc_auc|f1|f1_macro|accuracy|r2|rmse|mae."),
    goal: str | None = typer.Option(None, "--goal", "-g"),
    objective: str | None = typer.Option(None, "--objective"),
    max_cost: float | None = typer.Option(None, "--max-cost"),
    latency: float | None = typer.Option(None, "--deployment-latency-ms"),
    deployable: bool = typer.Option(False, "--deployable/--no-deployable"),
    ensemble: bool | None = typer.Option(
        None, "--ensemble/--no-ensemble",
        help="Also vote the panel as an ensemble (default: only when a --max-cost has "
             "room for it; it roughly doubles training time)."),
    output: Path = typer.Option(Path("./avaloka-model"), "--output", "-o"),
    local: bool = typer.Option(True, "--local/--managed"),
    execution: str | None = typer.Option(None, "--execution"),
    tier: str = typer.Option("community", "--tier"),
    hourly_rate: float = typer.Option(80.0, "--hourly-rate"),
    quiet: bool = typer.Option(False, "--quiet"),
    llm: bool = _llm_flag(),
    llm_provider: str | None = _llm_provider_opt(),
    llm_model: str | None = _llm_model_opt(),
):
    """Train, validate and optionally package a model to predict one column."""
    _check_metric(metric)
    output = _prepare_output(output)
    data, wl, _resolved = _load_or_die(data)
    _check_target(data, target)

    ava = _avaloka(quiet, llm, llm_provider, llm_model)
    if ava is not None:
        console.print(ava.greet())
        console.print(ava.workload_read(wl))
    else:
        console.print(Panel(f"[bold]Avaloka Predict[/bold] · target={target}\n[dim]workload:[/dim] "
                            f"{wl.lane.value} ({workload.rows_phrase(wl.n_rows, wl.estimated)})",
                            border_style="cyan"))

    ctx = MissionContext(
        kind=MissionKind.TRAIN, goal=goal or f"Predict '{target}'", data_source=data,
        output_dir=output, budget=Budget(limit_usd=max_cost), target=target,
        metric=metric, objective=objective, deployable=deployable, deployment_latency_ms=latency,
        ensemble=ensemble,
        execution_mode=_mode(local, execution), tier=tier, loaded_hourly_rate=hourly_rate)
    ctx.blackboard["workload"] = wl.as_dict()
    # Where the data really came from: the mission only sees the local copy.
    ctx.blackboard["resolved_source"] = _resolved.as_dict()
    ctx.blackboard["source_statistics"] = _resolved.detail.get("statistics", {})
    # A database source's catalogue and statistics (no row values), size-capped:
    # the connector contract's planner_metadata(), recorded with the plan.
    ctx.blackboard["planner_metadata"] = _resolved.detail.get("planner_metadata", {})

    try:
        result = _run_mission(ctx, train_fireflies(deployable), run_train, ava, wl, quiet)
    except BudgetExceeded as exc:
        console.print(f"[red]Budget exceeded:[/red] {exc}")
        raise typer.Exit(code=2)

    if deployable and result.summary.get("max_safe_deployment_level"):
        console.print(Panel(
            "[bold]Ship it[/bold]\nThe deployment package is ready. To stand up a REST API on "
            f"Kubernetes from the MLflow-packaged model:\n  [cyan]avaloka infer {output} "
            "--target kubernetes --apply[/cyan]", border_style="magenta", expand=False))


@app.command()
def chat(
    data: str | None = typer.Argument(None, help="Optional dataset to start from."),
    llm: bool = _llm_flag(),
    llm_provider: str | None = _llm_provider_opt(),
    llm_model: str | None = _llm_model_opt(),
):
    """Ask questions about a dataset conversationally, one turn at a time."""
    from avaloka.chat import run_chat
    run_chat(console, data=data, llm=llm or bool(llm_provider), provider=llm_provider,
             model=llm_model, notify=_llm_notice)


@app.command()
def batch(
    data: str = typer.Argument(..., help="Path to a (large) CSV or Parquet dataset."),
    goal: str = typer.Option("Full-dataset analysis", "--goal", "-g"),
    partitions: int = typer.Option(8, "--partitions", "-p", help="Number of swarm partitions."),
    target: str = typer.Option("local", "--target", help="local|kubernetes (KubeRay)."),
    image: str = typer.Option("avaloka-batch:latest", "--image", help="Ray worker image (k8s only)."),
    output: Path = typer.Option(Path("./avaloka-batch"), "--output", "-o"),
    apply: bool = typer.Option(False, "--apply", help="Actually submit the RayJob (kubernetes target)."),
    quiet: bool = typer.Option(False, "--quiet"),
    llm: bool = _llm_flag(),
    llm_provider: str | None = _llm_provider_opt(),
    llm_model: str | None = _llm_model_opt(),
):
    """Run the full (unsampled) analysis as an Apache Ray swarm; converge the result."""
    from avaloka import ray_batch
    from avaloka.serving import _have, _run

    ava = _avaloka(quiet, llm, llm_provider, llm_model)
    from avaloka.io import SourceError
    try:
        data, wl, _resolved = _resolve(data)
    except (FileNotFoundError, SourceError) as exc:
        console.print(f"[red]I can't reach that dataset:[/red] {exc}")
        raise typer.Exit(code=1)
    if ava is not None:
        console.print(ava.greet())
        console.print(ava.say(f"Batch mode. I'll split {workload.rows_phrase(wl.n_rows, wl.estimated)} "
                              f"into {partitions} "
                              "partitions, send a clone to each, and converge the exact statistics."))

    out = output.expanduser(); out.mkdir(parents=True, exist_ok=True)
    res = ray_batch.run_ray_local(data, n_partitions=partitions)

    from avaloka.util import write_json
    write_json(out / "batch_profile.json", res.converged)
    artifacts = ray_batch.write_batch_artifacts(out, data, image=image, n_partitions=partitions)

    t = Table(title=f"Converged full-dataset profile ({res.engine}, {res.n_partitions} partitions)")
    t.add_column("Column", style="cyan"); t.add_column("Role"); t.add_column("Missing%", justify="right")
    t.add_column("Summary")
    for c in res.converged["columns"]:
        if c["role"] == "numeric":
            summ = f"μ={c['mean']:.3g} σ={c['std']:.3g} [{c['min']:.3g}, {c['max']:.3g}]"
        else:
            top = c.get("top_values", [])[:2]
            summ = ", ".join(f"{x['value']}({x['count']})" for x in top)
        t.add_row(c["name"], c["role"], f"{c['missing_pct'] * 100:.1f}", summ)
    console.print(t)
    console.print(f"[bold]Exact rows analysed:[/bold] {res.converged['n_rows']:,} "
                  "(no sampling — partial sums combined losslessly).")

    if target == "kubernetes":
        console.print("\n[bold]KubeRay submission:[/bold]")
        cmds = ray_batch.submit_commands(artifacts["manifest"])
        for c in cmds:
            console.print(f"  [dim]{c}[/dim]" if c.startswith("#") else f"  [dim]$[/dim] {c}")
        if apply:
            if _have("kubectl"):
                ok, outp = _run(["kubectl", "apply", "-f", str(artifacts["manifest"])])
                console.print(f"  kubectl apply: {'[green]ok[/green]' if ok else '[red]failed[/red]'} — {outp[-160:]}")
            else:
                console.print("  [yellow]kubectl not found — submit the manifest from a cluster context.[/yellow]")
    if ava is not None:
        console.print(ava.say("All partitions are back and merged. That's the whole dataset, "
                              "exactly — not an estimate."))
    console.print(f"\n[bold green]Batch artifacts →[/bold green] {out}")


@app.command()
def infer(
    package: str = typer.Argument(..., help="Path to a train-mission output directory (--deployable)."),
    target: str = typer.Option("kubernetes", "--target", help="kubernetes (REST via Deployment+Service)."),
    image: str | None = typer.Option(None, "--image", help="Override the container image tag."),
    mlflow_uri: str | None = typer.Option(None, "--mlflow-uri", help="MLflow tracking URI to register/resolve the model."),
    registry: str | None = typer.Option(None, "--registry", help="Container registry to push to (e.g. ghcr.io/acme)."),
    apply: bool = typer.Option(False, "--apply", help="Actually build the image and apply the manifest."),
    push: bool = typer.Option(False, "--push", help="docker push after build (needs --registry)."),
    quiet: bool = typer.Option(False, "--quiet"),
    llm: bool = _llm_flag(),
    llm_provider: str | None = _llm_provider_opt(),
    llm_model: str | None = _llm_model_opt(),
):
    """Stand up a REST inference API on Kubernetes from a trained MLflow model."""
    from avaloka import serving
    from avaloka.util import write_json

    ava = _avaloka(quiet, llm, llm_provider, llm_model)
    try:
        plan = serving.prepare(package, target=target, image=image, mlflow_uri=mlflow_uri, registry=registry)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    if ava is not None:
        console.print(ava.say(f"Turning the model into a live REST API: MLflow → Docker "
                              f"({plan.image}) → Kubernetes → endpoint."))

    t = Table(title="Inference pipeline: MLflow → Docker → Kubernetes → REST")
    t.add_column("Stage", style="cyan"); t.add_column("Action"); t.add_column("Detail")
    for s in plan.steps:
        t.add_row(s["stage"], s["action"], s["detail"])
    console.print(t)
    console.print("\n[bold]Commands:[/bold]")
    for c in plan.commands:
        console.print(f"  [dim]$[/dim] {c}")

    if apply:
        console.print("\n[bold]Applying…[/bold]")
        plan = serving.apply(plan, push=push)
        for n in plan.notes:
            console.print(f"  [dim]·[/dim] {n}")
        if plan.endpoint:
            console.print(Panel(
                f"[bold green]REST API live[/bold green]  {plan.endpoint}\n"
                f"  health:  [cyan]curl {plan.endpoint}/health[/cyan]\n"
                f"  predict: [cyan]{serving.curl_example(plan.endpoint, plan.package_dir)}[/cyan]",
                border_style="green", expand=False))
        else:
            console.print("[yellow]Endpoint not resolved yet — see notes above "
                          "(LoadBalancer may still be provisioning).[/yellow]")
    else:
        console.print("\n[dim]This was a plan. Re-run with --apply to build and deploy.[/dim]")

    write_json(Path(plan.package_dir) / "deployment" / "inference_plan.json", plan.as_dict())
    if ava is not None and not apply:
        console.print(ava.say("Say the word (--apply) and I'll stand it up for real."))


@app.command()
def deploy(
    package: str = typer.Argument(..., help="Path to a train-mission output directory."),
    target: str = typer.Option("local", "--target", help="local|docker|kubernetes|ray."),
    level: int = typer.Option(2, "--level", help="Requested deployment level (1-4)."),
    approve: bool = typer.Option(False, "--approve", help="Human approval required for Level 4 (production)."),
    scale_to_zero: bool = typer.Option(False, "--scale-to-zero"),
    max_monthly_cost: float | None = typer.Option(None, "--max-monthly-cost"),
):
    """Check a trained model against the deployment gates and write a deploy plan."""
    try:
        plan = plan_deployment(package, target, requested_level=level, approved=approve,
                               scale_to_zero=scale_to_zero, max_monthly_cost=max_monthly_cost)
    except (FileNotFoundError, ValueError) as exc:
        console.print(f"[red]{exc}[/red]")
        raise typer.Exit(code=1)

    from avaloka.util import write_json
    write_json(Path(plan.package_dir) / "deployment" / "deploy_plan.json", plan.as_dict())

    t = Table(title="Deployment-level gates")
    t.add_column("Level"); t.add_column("Name"); t.add_column("Status"); t.add_column("Missing")
    for g in plan.gates:
        status = "[green]pass[/green]" if g["passed"] else "[yellow]blocked[/yellow]"
        t.add_row(str(g["level"]), g["name"], status, ", ".join(g["missing_artifacts"]) or "—")
    console.print(t)
    console.print(f"\nValidator cap: [bold]Level {plan.validator_cap}/4[/bold]  "
                  f"({LEVELS[plan.validator_cap]})")
    console.print(f"Requested: Level {plan.requested_level}  →  "
                  f"Achieved: [bold]Level {plan.achieved_level}[/bold] ({LEVELS[plan.achieved_level]})")
    if plan.blocked_reason:
        console.print(Panel(plan.blocked_reason, title="Gate", border_style="yellow"))
    console.print("\n[bold]Run:[/bold]")
    for cmd in plan.commands:
        console.print(f"  [dim]$[/dim] {cmd}" if not cmd.startswith("#") else f"  [dim]{cmd}[/dim]")


@app.command()
def coordinate(
    data: str = typer.Argument(..., help="Dataset URI: a path, sqlite:///db#table, s3://…, gs://…, az://…"),
    goal: str = typer.Option(..., "--goal", "-g", help="The decision the fleet must inform."),
    swarm: int | None = typer.Option(
        None, "--swarm", "-s",
        help="Number of Avaloka clones in the team. Not given: sized from the data (rows, bytes, "
             "row groups or partitions; Professional and Enterprise), then capped by your edition. "
             "Above the cap, the cap applies and one line says so.",
    ),
    workers: int | None = typer.Option(
        None, "--workers", "-w", help="Alias of --swarm, kept for existing scripts.",
    ),
    max_parallel: int | None = typer.Option(
        None, "--max-parallel", help="Maximum concurrent clones (defaults to --swarm)."
    ),
    kind: str = typer.Option("analyze", "--kind", help="analyze|train."),
    target: str | None = typer.Option(None, "--target", "-t", help="Target column (train)."),
    metric: str | None = typer.Option(None, "--metric", "-m"),
    deployable: bool = typer.Option(False, "--deployable/--no-deployable"),
    budget: float | None = typer.Option(None, "--budget", "-b", help="Per-sub-Avaloka cost ceiling (USD)."),
    output: Path = typer.Option(Path("./avaloka-fleet"), "--output", "-o"),
    quiet: bool = typer.Option(False, "--quiet"),
    llm: bool = _llm_flag(),
    llm_provider: str | None = _llm_provider_opt(),
    llm_model: str | None = _llm_model_opt(),
    verbose: bool = typer.Option(
        False, "--verbose", "-v",
        help="Narrate the team's progress as it happens: the brief, the shards, each clone "
             "leaving and returning, the merge.",
    ),
    debug: bool = typer.Option(
        False, "--debug",
        help="Everything --verbose says, plus every specialist step each clone ran and what "
             "she found. Local output only; it may show your column names.",
    ),
):
    """Multi-Avaloka — one main Avaloka fans a fleet of self-clones across the same
    dataset (each runs its own swarm on a shard) and converges one answer.

    The clones' answers to the goal are merged from their sufficient statistics
    (sums and counts add, means are weighted by rows), each clone's share is
    cited by its row range, and a figure that cannot be merged exactly (a
    median) is labelled approximate. The answer is printed and written to
    <output>/goal_analysis.json and <output>/executive_report.md.

    The source may live anywhere: a local file, a database table/query or cloud
    object storage — it's resolved to a local file before the fleet is dispatched.

    Every clone's work is traced separately: <output>/swarm_trace.json holds one
    record per clone step (what it received, each firefly's output and cost, what
    it returned, whether the merge selected it) and <output>/swarm_trace.jsonl
    streams the same records live, one per line, so another process can tail it.

    Three levels of narration. Default: results only. -v: the team's story —
    who took which shard and what each clone came back with. --debug: every
    specialist step inside every clone, with its own one-line output. Every
    sentence is produced from a trace record, so what is printed is what ran.
    """
    from avaloka.coordinator import MainAvaloka
    from avaloka.io import SourceError
    from avaloka.mission.context import MissionKind
    from avaloka.swarm_limits import limits_from_env
    from avaloka.swarm_narration import DEBUG, QUIET, VERBOSE, SwarmNarrative
    from avaloka.swarm_trace import SwarmTraceRecorder
    from avaloka.util import _default

    limits = limits_from_env()
    if swarm is not None and workers is not None and swarm != workers:
        raise typer.BadParameter(
            f"--swarm {swarm} and --workers {workers} disagree; pass one of them",
            param_hint="--swarm")
    workers = swarm if swarm is not None else workers
    # ``workers`` stays None when not asked for: the coordinator sizes the
    # fleet from the data and narrates the reason ("sizing" below); the
    # edition cap is applied after that and announced, never silently.
    level = DEBUG if debug else (VERBOSE if verbose else QUIET)

    ava = _avaloka(quiet, llm, llm_provider, llm_model)
    kind = kind.lower().strip()
    if kind not in {"analyze", "train"}:
        raise typer.BadParameter("must be 'analyze' or 'train'", param_hint="--kind")
    if kind == "train" and not target:
        raise typer.BadParameter("is required when --kind train", param_hint="--target")
    if workers is not None and workers < 1:
        raise typer.BadParameter("must be at least 1", param_hint="--swarm")
    if max_parallel is not None and max_parallel < 1:
        raise typer.BadParameter("must be at least 1", param_hint="--max-parallel")
    mk = MissionKind.TRAIN if kind == "train" else MissionKind.ANALYZE

    def on_progress(event: str, message: str) -> None:
        if event == "limit":
            # Shown even with --quiet: a capped request must never look like
            # the fleet the user asked for. This is the one sentence about the
            # cap; the narration states the effective size but does not nag.
            console.print(f"[yellow]{message}[/yellow]")
            return
        if quiet or level > QUIET:
            # Narrated runs tell the same events from the trace records, in
            # full sentences; the persona's one-liners would say them twice.
            return
        if event == "sizing":
            # The fleet was sized from the data; say how, before the cap.
            console.print(ava.say(f"I sized the fleet from the data — {message}.") if ava
                          else f"[magenta]Fleet[/magenta] sized from the data — {message}")
        elif event == "announce":
            console.print(ava.say(f"Cloning myself into {message} sub-Avalokas — each takes a shard "
                                  "of the same data and runs her own swarm.") if ava
                          else f"[magenta]Fleet[/magenta] dispatching {message} sub-Avalokas")
        elif event == "dispatch":
            console.print(f"  [magenta]✦[/magenta] {message}")
        elif event == "report":
            console.print(f"    [green]↩[/green] [dim]{message}[/dim]")
        elif event == "converge":
            console.print(ava.say(f"All copies are back. I merged them into one answer — {message}.")
                          if ava else f"[magenta]Fleet[/magenta] converged — {message}")

    if ava is not None:
        console.print(ava.greet())
    # The trace streams to swarm_trace.jsonl as it is recorded (flushed per
    # record, so a reader can tail it); swarm_trace.json is written at the end.
    out_dir = output.expanduser()
    out_dir.mkdir(parents=True, exist_ok=True)
    live = open(out_dir / "swarm_trace.jsonl", "a", encoding="utf-8")
    # The narration reads the very records the file gets, as they are
    # appended, so a printed sentence and a traced record cannot disagree.
    story = SwarmNarrative(level)

    def stream(record: dict) -> None:
        live.write(json.dumps(record, default=_default) + "\n")
        live.flush()
        for line in story.feed(record):
            console.print(Text.assemble(("  › ", "cyan"), line), soft_wrap=True)

    recorder = SwarmTraceRecorder(sink=stream)
    try:
        main = MainAvaloka(swarm_limits=limits)
        cr = main.coordinate(data, goal=goal, output_dir=out_dir, workers=workers,
                             kind=mk, target=target, metric=metric, deployable=deployable,
                             budget=budget, max_parallel=max_parallel, on_progress=on_progress,
                             recorder=recorder)
    except (FileNotFoundError, SourceError) as exc:
        console.print(f"[red]I can't reach that source:[/red] {exc}")
        raise typer.Exit(code=1)
    except ValueError as exc:
        console.print(f"[red]Invalid swarm request:[/red] {exc}")
        raise typer.Exit(code=2)
    finally:
        live.close()

    t = Table(title=f"Converged full-dataset profile ({cr.workers} sub-Avalokas, {cr.n_rows:,} rows)")
    t.add_column("Column", style="cyan"); t.add_column("Role"); t.add_column("Missing%", justify="right")
    t.add_column("Summary")
    for c in cr.converged_profile["columns"]:
        if c["role"] == "numeric":
            summ = f"μ={c['mean']:.3g} σ={c['std']:.3g} [{c['min']:.3g}, {c['max']:.3g}]"
        else:
            summ = ", ".join(f"{x['value']}({x['count']})" for x in c.get("top_values", [])[:2])
        t.add_row(c["name"], c["role"], f"{c['missing_pct'] * 100:.1f}", summ)
    console.print(t)

    s = Table(title="Fleet (each sub-Avaloka ran her own firefly swarm)")
    s.add_column("Sub-Avaloka", style="cyan"); s.add_column("Rows", justify="right")
    s.add_column("Verdict"); s.add_column("Manual min (est.)", justify="right")
    for sh in cr.shards:
        s.add_row(f"Ava-{sh.shard_id:02d}", f"{sh.n_rows:,}", str(sh.verdict or "—"),
                  f"{sh.manual_minutes:.0f}")
    console.print(s)

    answer = cr.answer or {}
    if answer.get("headline"):
        # The answer to the goal, merged from the clones' shares of it.
        console.print("\n[bold]Answer[/bold]")
        console.print(Text(answer["headline"]), soft_wrap=True)
        for c in answer.get("contributions") or []:
            console.print(Text("  · " + c["finding"]), soft_wrap=True)
        for a in answer.get("approximate") or []:
            console.print(Text(f"  Approximate — {a['statistic']}: {a['reason']}."), style="yellow",
                          soft_wrap=True)
    colour = {"pass": "green", "warn": "yellow", "fail": "red"}.get(cr.verdict, "white")
    console.print(f"\nConverged verdict: [{colour}]{cr.verdict.upper()}[/{colour}]  "
                  f"(max safe deployment level [bold]{cr.max_safe_deployment_level}/4[/bold])")
    if answer.get("verdict_cap"):
        console.print(Text(answer["verdict_cap"]), style="yellow", soft_wrap=True)
    console.print(_execution_line(cr))
    if cr.selected_model:
        m = cr.selected_model
        console.print(f"Selected model: [bold]{m['selected']}[/bold] "
                      f"({m['metric']} {m['score']:.4f}, from shard {m['from_shard']})")
    econ = cr.economics
    console.print(f"Fleet manual effort: [bold]{econ.estimated_manual_effort_hours:.1f}h[/bold] "
                  f"({MANUAL_EFFORT_CAVEAT}) · multiplier [bold]{econ.economic_multiplier:.1f}x[/bold]")
    console.print(f"\n[bold green]Fleet deliverables →[/bold green] {output}")
    console.print(f"Answer: {output / 'goal_analysis.json'} · report: {output / 'executive_report.md'}")
    console.print(f"Swarm trace: {cr.trace['records']} records, one episode per clone → "
                  f"{output / cr.trace['path']}")


def _execution_line(cr) -> str:
    """The fleet's Execution line: what the answer used, then what profiling used.

    The shard missions profile a working frame, which on a big shard is a
    sample, while the answer is merged from every row of each shard. One
    line read "100,000/4,000,000 rows in the shard missions' working frames
    · 2 sampled shards" directly under an every-row answer, so each part
    now names its own basis.
    """
    parts = [f"Execution: [bold]{cr.execution['parallelism']} concurrent sub-Avalokas[/bold]"]
    answer = cr.answer or {}
    shards = len(cr.shards)
    of_shards = f"{shards} shard{'s' if shards != 1 else ''}"
    if answer.get("basis") and not answer.get("sampled"):
        parts.append(f"answer: every row of {of_shards} ({cr.n_rows:,} rows)")
    elif answer.get("sampled"):
        parts.append("answer: estimated from samples (see above)")
    sampled = [sh for sh in cr.shards if sh.sampling.get("sampled")]
    if sampled:
        sizes = sorted({int(sh.sampling.get("n_working_rows") or 0) for sh in sampled})
        each = f"{sizes[0]:,}" if len(sizes) == 1 else f"{sizes[0]:,} to {sizes[-1]:,}"
        which = "per shard" if len(sampled) == shards else f"in {len(sampled)} of {of_shards}"
        parts.append(f"profiling: samples of {each} rows {which}")
    else:
        parts.append("profiling: every row")
    return " · ".join(parts)


# ``benchmark`` is a sub-app rather than a plain command so that ``serve`` can
# hang off it: the owner asked to look at the results in a browser, and
# ``avaloka benchmark serve`` is where someone would look for that. The
# callback runs the suite when no subcommand is given, so plain
# ``avaloka benchmark`` keeps working exactly as before.
from avaloka.catalog.cli import catalog_app  # noqa: E402  (typer sub-app; the store is imported lazily)

app.add_typer(catalog_app, name="catalog")

benchmark_app = typer.Typer(
    help="Run the benchmark against this CLI, or serve its scorecard.",
    invoke_without_command=True)
app.add_typer(benchmark_app, name="benchmark")


@benchmark_app.callback(invoke_without_command=True)
def benchmark(
    ctx: typer.Context,
    family: str | None = typer.Option(
        None, "--family",
        help="data_engineering|data_science|format_comprehension|conversational_scorers|"
             "conversational_product."),
    kaggle: bool = typer.Option(False, "--kaggle", help="Include Kaggle-dataset tasks (if downloaded)."),
    edgar: bool = typer.Option(False, "--edgar",
                               help="Include the real SEC EDGAR filing task (network; "
                                    "needs AVALOKA_EDGAR_USER_AGENT)."),
    live: bool = typer.Option(False, "--live",
                              help="Run the conversational family against a real provider "
                                   "(local model first, then Groq; never Anthropic)."),
    output: Path | None = typer.Option(None, "--output", "-o", help="Artifacts dir (default: temp)."),
    json_out: Path | None = typer.Option(None, "--json", help="Write the scorecard JSON here."),
    html_out: Path | None = typer.Option(None, "--html",
                                         help="Write a self-contained HTML scorecard here."),
):
    """Run the data-engineering + data-science benchmark against this CLI."""
    if ctx.invoked_subcommand is not None:
        return
    import json as _json
    import tempfile

    from avaloka.benchmark.runner import BenchmarkRunner
    from avaloka.benchmark.suite import all_tasks

    tasks = all_tasks(include_kaggle=kaggle, include_edgar=edgar)
    if family:
        tasks = [t for t in tasks if t.family == family]
    base = output.expanduser() if output else Path(tempfile.mkdtemp(prefix="avaloka-bench-"))
    console.print(f"Running [bold]{len(tasks)}[/bold] benchmark tasks → [dim]{base}[/dim]")
    card = BenchmarkRunner(base, verbose=False, edgar=edgar).run(tasks)

    if family in (None, "conversational_scorers", "conversational_product"):
        from avaloka.benchmark.conversational import conversational_results
        for result in conversational_results(live=live):
            if family in (None, result.family):
                card.add(result)

    t = Table(title="Avaloka benchmark scorecard")
    t.add_column("Task", style="cyan"); t.add_column("Source"); t.add_column("Score", justify="right")
    t.add_column("Result")
    for r in card.results:
        skipped = r.error and "unavailable" in r.error
        mark = "[green]PASS[/green]" if r.passed else ("[yellow]SKIP[/yellow]" if skipped else "[red]FAIL[/red]")
        t.add_row(r.task, r.source_scheme, f"{r.score:.2f}", mark)
    console.print(t)
    for fam, score in card.by_family().items():
        console.print(f"  [dim]{fam}[/dim] {score:.2f}")
    console.print(f"[bold]OVERALL[/bold] {card.overall_score:.2f}  "
                  f"({card.as_dict()['n_passed']}/{card.as_dict()['n_runs']} runs passed)")
    # A guard is green the day it is written, so it is counted apart from the
    # assertions: it is not evidence that one of them holds.
    counts = card.by_category()
    console.print(f"  [dim]assertions[/dim] {counts['assertion']['passed']}/"
                  f"{counts['assertion']['total']} passed   "
                  f"[dim]guards[/dim] {counts['guard']['passed']}/{counts['guard']['total']} held")
    if json_out:
        json_out.expanduser().write_text(_json.dumps(card.as_dict(), indent=2))
        console.print(f"[green]Scorecard →[/green] {json_out}")
    if html_out:
        from avaloka.benchmark.report import write_html
        write_html(card.as_dict(), html_out.expanduser())
        console.print(f"[green]HTML scorecard →[/green] {html_out}")
    hard = [r for r in card.failures() if not (r.error and "unavailable" in r.error)]
    if hard:
        raise typer.Exit(code=1)


@benchmark_app.command("serve")
def benchmark_serve(
    scorecard: Path = typer.Option(Path("scorecard.json"), "--scorecard",
                                   help="The scorecard JSON (or .html) to serve."),
    port: int = typer.Option(8765, "--port", help="Port (default 8765)."),
):
    """Serve the HTML scorecard on localhost so the results can be read in a browser.

    Binds the loopback interface only. Nothing else on the filesystem is
    served -- the handler answers the scorecard routes and 404s everything
    else, rather than translating request paths into file paths.
    """
    from avaloka.benchmark.serve import serve
    serve(scorecard.expanduser(), port=port)


@app.command()
def version():
    """Print the Avaloka version."""
    console.print(f"avaloka {__version__}")


if __name__ == "__main__":
    app()


# --------------------------------------------------------------------------


def main() -> None:
    """Entry point with a boundary that turns crashes into sentences.

    The dataset is loaded lazily inside the mission, so a malformed file
    surfaces several agents deep — well past the pre-flight checks. Without a
    boundary here the user sees a pandas stack frame and has to guess which of
    their inputs caused it. Set ``AVALOKA_TRACEBACK=1`` to get the trace back
    when you are the one debugging Avaloka rather than your data.
    """
    import os
    import sys

    try:
        app()
    except (typer.Exit, SystemExit):
        # click has already translated these into an exit status; re-raising
        # typer.Exit outside click's runtime just prints it as an exception.
        raise
    except KeyboardInterrupt:
        console.print("\n[yellow]Stopped.[/yellow] Nothing was left half-written.")
        sys.exit(130)
    except Exception as exc:
        if os.getenv("AVALOKA_TRACEBACK"):
            raise
        from avaloka.io.loader import UnusableDataset

        if isinstance(exc, UnusableDataset):
            console.print(f"[red]That dataset isn't something I can analyse.[/red]")
            console.print(f"[dim]{exc}[/dim]")
        else:
            # The exception is for the debug log (and AVALOKA_TRACEBACK=1), not
            # the user's screen: its text can carry values from the data.
            import logging

            logging.getLogger("avaloka.cli").debug("unrecovered error", exc_info=exc)
            console.print("[red]I hit a problem I couldn't recover from.[/red]")
            console.print("[dim]If the file has ragged rows, mixed delimiters or an unusual "
                          "encoding, fixing the export is usually the quickest path. "
                          "Run again with AVALOKA_TRACEBACK=1 for the full trace.[/dim]")
        sys.exit(1)
