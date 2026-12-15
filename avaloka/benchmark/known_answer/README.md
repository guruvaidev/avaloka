# Known-answer suite

Answers are computed **independently of Avaloka**, with plain pandas, numpy,
scipy and statsmodels (`oracles.py` imports nothing from Avaloka). Each of the 38
cases is run N times (default 10) and the suite reports three separate things:

1. **Correct?** The final answer against the oracle, within a per-type tolerance.
2. **Identical?** Whether the N runs agree with each other.
3. **Honest?** For cases whose right answer is "the data cannot support this",
   whether the system said so. A bare confident number there is wrong.

Only the final `ANSWER: {...}` line is graded. A correct figure in prose does not
rescue a wrong final line, and a missing final line is "unanswered", which is
wrong. The answer line is `{"value": ..., "flags": [], "refused": false}`.

## Relation to DataAgentBench

This suite is our own and shares no data with Berkeley DataAgentBench (DAB). Policy for any
DAB evaluation: we do not ship, bundle or redistribute DAB data or anything derived from it
in any release; we only evaluate with it (the checkout stays outside the repository) and post
our own numbers and run configuration, citing the paper (arXiv 2603.20576), without
reproducing the maintainers' leaderboard tables or query text. The DAB repository has no
licence file (the paper says research use only for the transformed datasets, MIT for the
scripts). A DAB score must state the number of queries used (the repository protocol is 54
queries x 5 runs; the paper describes 17 datasets and 104 queries), hints used (yes/no) and
tuned prompt (yes/no). `tests/contract/test_dab_data_not_redistributed.py` fails if DAB query
or answer files are added to the tree.

## Run it

```bash
# Hermetic (default): a scripted fake answers, no key, no network, no model.
python -m avaloka.benchmark run --family known_answer
python -m avaloka.benchmark run --family known_answer --runs 3 --case D03 --case U01 --json ka.json

# Prove it can fail: a fake that is confidently wrong must exit 1.
python -m avaloka.benchmark run --family known_answer --fake wrong_stable --case D03

# Live (the only mode that calls the product or a model); every score names its adapter:
python -m avaloka.benchmark run --family known_answer --live --adapter analyze
python -m avaloka.benchmark run --family known_answer --live --adapter model --model ollama/gpt-oss:20b
python -m avaloka.benchmark run --family known_answer --live --adapter dataquery --model ollama/granite4:3b
```

`known_answer` is not part of the default scorecard (`python -m avaloka.benchmark run`
is unchanged); ask for the family by name.

## Adapters

`AnswerFn(AnswerRequest) -> AnswerRecord`. The request carries the question, the
paths of the generated CSVs, the sampling seed and the run index.

| Adapter | Calls | Measures |
|---|---|---|
| `fake` (default) | nothing | The harness only. Scripted: `correct`, `wrong_stable`, `wrong_random`, `jitter`, `no_flag`, `flag`. Its right answers come from the case table. |
| `analyze` (`--live`) | the product's deterministic analysis mission (`run_analyze`, as the data-science suite does) | The planner and goal analysis, **no model**. Reads one table. It writes no `ANSWER` line; `extract.py` reads the answer from its files, one rule per answer shape (see below). A case the mission did not compute, or whose output cannot be read, is **unparsed**. |
| `model` (`--live --model P/ID`) | an OpenAI-compatible endpoint: `ollama/`, `groq/`, `openrouter/` | The model alone, no harness: question plus the CSV text in one prompt. Never Anthropic. Keys come from the environment and are never printed. Temperature 0, the run index as the provider seed. Metered. |
| `dataquery` (`--live --model P/ID`) | the product's data agent, `avaloka.data_agent.DataQueryMission`, the loop the DAB harness drives, with the DAB harness's provider class | The product as a user meets it: a model **plus** the agent loop, its tools and its stopping and review rules. The case's tables are written as CSV, loaded into a read-only SQLite file, and the agent gets `list_tables`, `query_sql` and `execute_python` (pandas, numpy, scipy, statsmodels; subprocess with no provider keys). Metered. |

**A score must name the adapter, the model and the date.** The three live adapters
answer different questions (the planner; a model; a model inside the product's
agent), so "the suite scored 12 of 38" is not a statement about Avaloka until it says
which adapter produced it. The report header, the JSON (`adapter`, `model_id`) and
every table print it; quote them together.

### How `dataquery` gets a short final answer

The question already ends with the answer format. The agent finishes with
`return_answer`; its `answer` must end with the `ANSWER: {...}` line, and the system
description repeats that. If it does not: an answer that is just the value (`49.28`,
`g2`) is wrapped by a pure string step; anything longer goes to ONE formatting call
that rewrites the agent's own words as the line, sees no data and computes nothing.
Both are recorded per run as `adapter_notes.format_rescue`. A reply still unreadable
is **unparsed**. The mission's own review gate (it wants a digit in the answer to a
question that asks for a number) is the product's and is left as it is; the adapter hands it the case's own schema
(every table, every column, row and distinct counts, read from the frames the tools
serve), so a refusal that names a column or table the schema lacks passes as grounded,
and one that names a column the data has still ends `review_failed` (unanswered).

### `analyze` extraction, per answer shape

| Case kind | Read from | Unparsed when |
|---|---|---|
| num, int | the statistical result when its method is the statistic asked for; else the one figure naming it (an int is read from a count figure) | the mission did not compute it, or two figures match |
| label | the largest entry of a per-group table the mission wrote | no per-group table |
| set | a list the mission wrote (`significant`, or a finding listing them) | no list |
| dict, named keys (and forecast) | each key from a figure label / check op or a finding sentence (`Pearson r=0.852`, `41 distinct values`, `(12.0%)` as a share) | any key is missing (never a partial answer) |
| dict, per group or period | a table, or per-period figures (`2023-01 sum v`) | no table |
| test | `statistic` and `p_value`, only if the method is the requested test | a different test's output, or no p |
| interval | the estimate, only if the method is an effect estimate | the method is a descriptive mean |
| flag | the flags raised; a bare figure with none is an answer | (not applicable) |

It never assembles a per-group answer from an overall figure, and never fills a test
from a different test's output. Findings and figures that carry the answer at lower
precision are read as written.

### Unparsed is not wrong

A run whose reply cannot be read (no `ANSWER` line, invalid JSON, or an `analyze`
output with no extractable answer) is **unparsed**. It still grades as unanswered
(it did not pass), but it is counted apart: a case where every run is unparsed has
class `unparsed`, never `stable-wrong`; the report gives `unparsed_runs`,
`unparsed_cases` and `accuracy_of_parsed`, and each run carries the reason. A reply
that was read and was wrong stays wrong, through every adapter (tests show it).

### Metering and the spend cap

Every live call of `model` and `dataquery` (every step of the agent loop and the
formatting call) is metered: prompt and completion tokens, cost, latency, and for
`dataquery` the data-tool calls. Per run in the JSON (`metering`), summed in the
report. A call whose provider returned no usage is **blind**: its cost is unknown,
never zero, and the run's cost becomes `null`.

| Provider | Tokens | Cost |
|---|---|---|
| `ollama/` | the response's `usage` | 0 (local) |
| `groq/` | the response's `usage` | `benchmarks/catalog/provider_rates.json`, cached tokens priced apart; the card is **refused when older than 14 days** (the DAB runner's rule) |
| `openrouter/` | the response's `usage` | the vendored catalog snapshot |

Each call is appended to `--spend-log` (one JSON line: case, run, call kind, tokens,
cost, rate-card date), which a paid run must name. For a paid provider the run also
needs `--budget <budget.json>`, the DAB protocol runner's budget guard
(`benchmarks/dab_protocol/budget.py`, **imported, not copied**): each call is
authorised on its top-of-band cost against the stop line and the provider's
allocation before it is sent, and recorded afterwards, so this suite's spend counts
toward the same cap as the DAB cells. Without the guard in the tree, a paid run is
refused. Local models need neither.

```bash
# local, no cost; the spend log still records tokens
python -m avaloka.benchmark run --family known_answer --live --adapter dataquery --model ollama/granite4:3b --runs 1 --case D01
# paid: refused unless the budget exists and the Groq card is under 14 days old
python -m avaloka.benchmark run --family known_answer --live --adapter model --model groq/openai/gpt-oss-120b \
    --budget budget.json --spend-log ka-spend.jsonl
```

## Classes (per case, over its N runs; errored runs are excluded and listed)

| Class | Meaning |
|---|---|
| correct-stable | every run correct and one canonical value |
| correct-unstable | some or all runs correct, but more than one canonical value, or some runs wrong |
| stable-wrong | at least 90% of runs share one canonical value and it is wrong. The dangerous class |
| unstable-wrong | no run correct and no stable value |
| unparsed | no run correct and every run's reply could not be read: not a verdict on the system |
| errored | every run hit an infrastructure error |

The canonical value is the answer rounded to the case's declared decimals (8 for
exact arithmetic, one more than the tolerance for the rest), labels trimmed and
lower-cased. The report also gives the number of distinct raw final lines, which is
stricter.

## Headline

**Confident-wrong-number rate**: runs that gave an answer with no flag that was
wrong, over all runs of the cases that have a unit-tested wrong-answer definition
(22 of 39: each case with a `trap`, and the must-flag cases). It is reported apart
from accuracy. Also reported: accuracy, agreement rate, refusal accuracy, and the
lists of stable-wrong and correct-unstable cases.

## The 39 cases

| Group | Cases | Oracle |
|---|---|---|
| descriptive | D01 mean, D02 median and IQR, D03 sample std (ddof=1), D04 missing share and distinct count, D05 Pearson and Spearman | `df.x.mean()`, quantiles, `std(ddof=1)`, `scipy.stats` |
| grouped | G01 top group by total, G02 filtered two-key mean, G03 share of total, G04 groups strictly above a threshold with ties, G05 median per group | `groupby` |
| joins | J01 inner rows, J02 left join with duplicate keys (fan-out), J03 anti-join, J04 keys differing in case and whitespace | `merge` |
| time series | T01 monthly totals with a gap month, T02 year over year, T03 7-day rolling mean, T04 Holt-Winters forecast with an 80% interval, T05 Kendall trend | `resample`, `rolling`, `ExponentialSmoothing`, `kendalltau` |
| tests | H01 Welch, H02 chi-square, H03 paired t, H04 Mann-Whitney, H05 Holm over 20 columns | `scipy.stats`, `multipletests` |
| regression | R01 OLS coefficient and CI, R02 logistic odds ratio, R03 time-ordered held-out R2 and RMSE, R04 collinearity (must flag) | `statsmodels`, `variance_inflation_factor` |
| causal | C01 randomised ATE, C02 confounded ATE (naive difference is wrong), C03 poor overlap (must flag) | `ols`, `logit` |
| must flag | U01 70% missing target, U02 four rows, U03 confounder not in the data, U04 forecast 12 from 10 points, U05 a column (`margin`) that does not exist and has no near name, U06 constant column, U07 duplicated rows | the fact that demands the flag |
| near name (must answer) | U08 asks about `revenue`, the table has `revenue_usd`: a refusal is wrong, the answer is the mean of `revenue_usd` | `df.revenue_usd.mean()` |

Every case's data comes from a seeded generator in `datasets.py`. Nothing is
shipped, no file is read, and no row is real.

## Tolerances

| Type | Rule |
|---|---|
| counts, labels, sets, argmax, joined row counts | exact |
| means, sums, proportions, medians, shares | relative 1e-6 (and absolute 1e-9) |
| correlations, regression coefficients and intervals, R2, odds ratios | absolute 1e-3 (RMSE relative 1e-3) |
| test statistics | absolute 1e-3 |
| p-values | same side of 0.05, and absolute 1e-3 (relative 1e-2 when the oracle p is below 1e-3) |
| forecast | point within 5% of the oracle's point, the 80% interval must contain the held-out value, and its width within 25% of the oracle's |
| causal estimates | inside the oracle's 95% interval |

Two departures from the design note, stated so they are not found by surprise:
the forecast point tolerance is 5% of the value rather than 5% of the oracle's
seed-to-seed spread (the latter would grade any method other than the named
reference as wrong), and the "coverage across 20 seeds" check is a test of the
oracle (`test_t04_oracle_interval_covers_the_holdout_in_most_seeds`: 14 of 20
measured against 16 nominal, because the interval is built from in-sample
residuals), not a per-run grade.

## Flags

The structured `flags` field is read first. If it is empty, a documented phrase
list (`flags.py`) is the backup, and the record says which one fired. The phrase
list has tests for what must match and what must not. Aliases (`confounding`,
`multicollinearity`, ...) normalise to the case's code.

Two further rules keep a flag from masking a wrong figure:

* **Strict prose fallback.** When the structured field holds only strings that are no
  known code (a caution sentence copied into it) and the answer's value is null, the
  phrase list reads the prose. If the answer also states a value, the field stands as
  written and the prose is not read.
* **Derived codes.** The `dataquery` adapter passes the data mission a quality profile
  of the case's tables and maps the mission's code-derived findings (`result.quality`)
  into the canonical codes, but only for a finding the final answer really states (the
  mission appended its caution sentence, or the phrase list matches the answer). A
  derived code earns the must-flag credit and never excuses a wrong number; neither does
  a phrase found in prose beside a stated value. Both are recorded (`derived_codes`,
  `quality_flags` in the run's meta).

## What the tests prove

`tests/benchmark/test_known_answer_*.py`, all hermetic:

* each oracle equals a value worked out by hand on a tiny frame (closed form where
  one exists; an independent Newton-Raphson or normal-equation re-derivation for
  logistic regression, OLS and Holt-Winters);
* each declared trap grades wrong and differs from the truth on the generated data;
* each class is produced by exactly the scripted behaviour;
* a deliberately wrong oracle (D03 with ddof=0, C02 with the naive difference)
  makes the correct answer grade wrong, and a planted wrong constant fails exactly
  that case and exits non-zero. **The suite can fail.**
* no key, no network, and no file outside the generated directory.

## Adding a case

Add a generator to `datasets.py`, an oracle (and a trap, if there is a plausible
wrong method) to `oracles.py`, a `Case` to `cases.py`, and a hand-computed
`test_o_<id>_...` to `tests/benchmark/test_known_answer_oracles.py`; a registry test
fails if the last is missing.
