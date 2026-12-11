# Records for `docs/benchmarks/2.0.0-pinned-run.md`

Rendered by a script from the run ledger and the harness JSON of the run on commit
`4baa755b363bb034a71a801fdf65b0ad9feae164`. Only task id, pass flag, error class, counts, Wilson intervals,
spend and labels are kept. No trajectories, no DAB question text, no validator output, no gold answers and
no leaderboard tables (DataAgentBench is evaluate-only; see `docs/benchmarks/dab-protocol-runner.md`).

| Folder | Contents |
| --- | --- |
| `dab/` | internal copy only, not part of the public tree: one JSON per DAB cell (model, scope, counts, per-task `{id, passed, error_class}`, spend and its source) |
| `ds/` | model-alone data-science cells: per task/trial pass flag and score |
| `scorecards/` | the deterministic CLI scorecards and Tracks 1/4/5 reports |
| `conv/` | conversational track counts per probe; the row ran on the pin plus benchmark-harness commit `e85e8290` |
