# Skills: what the planner knows before it reads a row

A **skill** is one `SKILL.md` under `avaloka/skills/<domain>/<name>/`. Its YAML front
matter is machine-readable (the planner binds roles to columns, picks the steps, applies
the checks, and shapes the report); its body is for a person (when to use it, what to
clarify first, the method, the statistical guards, the report).

The point of the catalogue is that the planner **knows right away what to do** for a
class of question, with the guards that make the answer defensible already written
down, instead of improvising them per run.

The contract is `avaloka/skills/schema.py` (design: `docs/design/1.7-ANALYSIS-SKILLS.md`).
Every vocabulary in it is closed: an out-of-vocabulary value is a parse failure, never a
coerced default. This PR extends it to **v1.1** for the breadth catalogue; the list of
additions is in the PR description and in `tests/skills/test_schema_v11.py`.

## Files

| file | what it is |
|---|---|
| `CATALOG.md` | the index: every skill, level, domain, source blogs, topics, status (rendered) |
| `BACKLOG.md` | planned primitives and the skills waiting on each (rendered) |
| `TOPICS.md` | course-topic names a skill may cite, by course (names only) |
| `PUBLIC_DATASETS.md` | the licence-checked public datasets a skill may name, with attribution |
| `avaloka/skills/schema.py` | the contract: parser, validator, resolver |
| `avaloka/skills/primitives.py` | what a `primitive:` step may use: `implemented` (with import path) or `planned` |
| `avaloka/skills/catalog.py` | thin layer: topics, public datasets, the rendered docs |
| `avaloka/skills/datasets/<name>.py` | seeded `generate()`, planted `TRUTH`, `reference()`, `check()`, `dataset` adapter, and `ROLES` / `SQL_PARAMS` / `SQL_EXPECT` for running the skill's SQL |
| `avaloka/skills/sqlrun.py` | renders a skill's `sql:` steps against its generator frame and runs them in DuckDB |
| `tests/skills/golden/<domain>/<name>/expected.json` | the reference result at the seed, for every ready skill |
| `tests/skills/` | the schema's tests (`test_schema.py`, `test_catalog.py`), the breadth tests (`test_breadth.py`), the SQL execution test (`test_sql_steps.py`), the v1.1 bites |

## Status is a test result

`ready` means every `uses:` resolves to a primitive on disk **and**
`tests/skills/test_breadth.py::test_ready_skill_recovers_planted_truth` ran the skill's
`reference()` on its generator and `check()` passed, **and** the result equals the
golden. A skill whose steps name a `planned` primitive must say `status: planned`; a
planned skill whose steps all resolve fails ("promote it"). Nothing passes silently in
either direction.

## The SQL steps run

A `sql:` step's `query` is a template: `{role}` for the columns the planner binds,
`$name` for constants the question supplies, and earlier steps' ids as relations.
`tests/skills/test_sql_steps.py` renders every breadth skill's queries with the dataset
module's `ROLES` (role → generated column) and `SQL_PARAMS`, runs them in DuckDB on the
generated frame, and fails on any step that errors or returns nothing; `SQL_EXPECT`
asserts a step's output against what `reference()` computes for the same quantity.
A query that parses is not thereby a query that runs; this is the test that says it does.

## Goldens and platform drift

Four goldens carry a per-field relative tolerance (`tolerances` in `expected.json`,
1e-6..1e-4) on float fields produced by an iterative fit (Holt-Winters, STL): the BLAS
behind numpy (Accelerate on macOS, scipy-openblas on Linux) moves the optimum in the
fifth significant figure. `check()` and the planted truth are identical on both. The
loader refuses a tolerance on an int, bool, string or unknown field, and a test
perturbs each tolerated field by 1% to show the compare still bites.

One golden (`time_series/forecast-with-intervals`) instead gives fields fixed bounds,
`"ranges": {field: [lo, hi]}`: its interval width and mean absolute backtest residual.
The loader refuses a range on a non-float or unknown field, one that does not hold the
recorded value, or one with either bound more than 0.01% from it. Some mistakes leave
every golden number unchanged (a different coverage level among 80% to 90%, a signed
maximum residual); `test_breadth.py` has a focused test for each.

A relative tolerance cannot rescue a fit that is ill-conditioned. Fix or bound the
parameters first: that skill's reference now runs Holt-Winters with fixed smoothing
weights and heuristic initial states.

## Adding a skill

1. Copy `avaloka/skills/statistics/two-sample-comparison/` and its dataset module
   `avaloka/skills/datasets/two_sample_comparison.py`.
2. Stay inside the closed vocabularies in `schema.py` and `primitives.py`; cite topics
   from `TOPICS.md`; name public data only from `PUBLIC_DATASETS.md`. Write each check as
   `{id, guard}` — the id is machine-checked, the guard sentence carries the number.
3. Plant a truth the method must recover; write `reference()` with the guards and
   `check()` with tolerances that would fail if a guard were dropped. Bind `ROLES`
   (and `SQL_PARAMS`) so the SQL steps run on the generated frame.
4. Generate the golden (`python -m avaloka.skills.catalog --write` renders the docs;
   the golden is `expected.json` = `{"truth", "reference"}` from the seed), then
   `pytest tests/skills`.

## Wording tiers

A skill's checks say which words the report may use (`causal_wording`). Observed
groups give "differs between" / "associated with"; a randomised experiment or an
identified quasi-experimental design (with its assumptions tested, not assumed) may
say "effect" / "caused". This mirrors the recipe library's causal-claim guard.
