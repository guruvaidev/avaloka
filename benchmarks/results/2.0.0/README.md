# Records for `docs/benchmarks/2.0.0-pinned-run.md`

Rendered by a script from the run ledger and the harness JSON of the run on commit
`4baa755b363bb034a71a801fdf65b0ad9feae164`. Only task id, pass flag, error class, counts, Wilson intervals,
spend and labels are kept. No trajectories, no DAB question text, no validator output, no gold answers and
no leaderboard tables (DataAgentBench is evaluate-only; see `docs/benchmarks/dab-protocol-runner.md`).

**Note on these DataAgentBench figures:** part of the data agent's answer checking and
prompting was written from failures on specific benchmark questions. The figures were measured
before those parts were replaced with general rules, and the effect on them was not measured.
They are kept as published.

The run records label these cells "tuned prompt: no". That label is not supportable: one instruction
in the system prompt came from a fix for convergence on a benchmark.

**What the model is shown.** These figures were measured before the DAB runner added a source
profile to the prompt. In later runs it does, with sample values from the data
(`share_values=True`); the product default shares only names, types and counts.

| Folder | Contents |
| --- | --- |
| `dab/` | internal copy only, not part of the public tree: one JSON per DAB cell (model, scope, counts, per-task `{id, passed, error_class}`, spend and its source) |
| `ds/` | model-alone data-science cells: per task/trial pass flag and score |
| `scorecards/` | the deterministic CLI scorecards and Tracks 1/4/5 reports |
| `conv/` | conversational track counts per probe; the row ran on the pin plus benchmark-harness commit `e85e8290` |

<!-- eff2d8db:start -->
**`eff2d8db` run (section 9 of the report):** per-task records are in `dab/eff2d8db/`, internal only
like the rest of `dab/`.
<!-- eff2d8db:end -->
