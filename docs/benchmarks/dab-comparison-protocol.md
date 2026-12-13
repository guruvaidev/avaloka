# Protocol for the next DataAgentBench comparison

Written before any run. A change to this file after a cell has started is a deviation and is listed with the results.

## Arms

| arm | model id | route |
|---|---|---|
| A | `openrouter/anthropic/claude-sonnet-5.5` | OpenRouter |
| B | `openrouter/openai/gpt-5.6-terra` | OpenRouter |
| C | `groq/openai/gpt-oss-120b` | Groq |

Claude Haiku is not an arm of this comparison. Its earlier results stay published.

## One commit for every arm

All arms run on one commit, taken after the harness fixes merge and recorded before the first cell. The commit does
not change between arms. A harness fix found necessary during the run means a new commit and every arm run again,
with the abandoned cells listed.

## What is run

* DataAgentBench, 54 queries, hints off, isolation required, evaluate-only.
* Prompt label `--tuned no` only if the pinned commit has general question rules in place of the
  ones written from benchmark failures. The earlier published cells carry that label and should not
  have.
* The DAB runner shows the model sample values from the data (`share_values=True`; the data is
  public benchmark data). The product default is names, types and counts. Every results page says
  so.
* 3 trials per query for every arm. If the budget does not cover 3, every arm gets 1; arms never get different counts.
* The upstream protocol is 5 runs per query, so these are not official DAB results and are labelled so.

## Settings, fixed before the run

| setting | value |
|---|---|
| reasoning effort, arms A and B | `AVALOKA_DAB_REASONING_EFFORT=medium` |
| reasoning effort, arm C | not sent (the server default), as in the earlier runs |
| prompt caching | arm A: `AVALOKA_DAB_PROMPT_CACHE=1`; arms B and C cache on the provider's side |
| agent limits | the harness policy in the pinned commit, unchanged (no `AVALOKA_DAB_MAX_*` override) |

Effort names are not equivalent between vendors, and the routes differ. Both are stated with the results. Every cell
records its settings in its ledger and report.

## Probe before the cells

Two fixed queries (`dab:googlelocal:2`, `dab:music_brainz_20k:1`, the cheapest in the earlier traces), one trial,
arms A and B, at most $0.20 per arm, ledgered under cell ids ending `-probe`. It checks only that tool calls work at the chosen effort and that billed cost and cache fields are logged.
Probe passes and failures are never counted. If a setting has to change, the change is written here before the cells.

**Probe outcome (code `127b75b6`, $0.08 billed).** Both arms called tools and returned answers at
`medium` effort; `usage.cost`, cache reads and cache writes were logged for every call; after a task's first call most
of each prompt was a cache read. Output per call was 109 to 252 tokens for Sonnet 5.5 (no reasoning tokens reported)
and 66 to 309 for gpt-5.6-terra (0 to 108 of them reasoning), so the lower figures of the estimate below are the
likelier ones. Two short queries say little about long ones. No setting was changed.

## Reporting

* Headline: pass@1 as the harness defines it (mean over datasets of the mean per-query pass rate).
* Pooled passes over trials with a Wilson 95% interval. Trials of one query are not independent, so this interval is
  narrower than the evidence supports; the number of queries passed in at least 2 of 3 trials, with its Wilson
  interval over 54 queries, is reported beside it and is the one to compare arms with.
* Intervals that overlap are reported as no demonstrated difference.
* Per-query flips against the published earlier records.
* Cost as billed (`usage.cost`) for OpenRouter, own logs times list price for Groq, with tokens and time.

## Failures, retries and what may not happen

* An outage trial (provider, start or provisioning error) is retried once with `--retry-infra`. If it fails again it
  is a non-pass in the headline, it is listed, and the pooled rate without outages is shown for diagnosis only.
* A harness timeout is a non-pass, not an outage.
* No other re-run. No cell is repeated to improve a number, no query is dropped, no prompt or limit is changed after
  a result has been seen.
* Every attempt, refusal and retry is in the hash-chained ledger, including abandoned ones.
* Earlier results stay published next to the new ones, each with its commit.
* Published records hold task ids and pass flags only; no DAB data, question text or trajectories.

## Commands

A new budget file with the approved amount, split by provider, then one cell at a time:

```bash
P="python -m benchmarks.dab_protocol"
$P budget-init --budget "$B/budget.json" --cap "$CAP" --allocate openrouter="$OR_USD" --allocate groq="$GROQ_USD"

# arm C first needs its Groq price recorded: $P budget-rate --budget "$B/budget.json" --provider groq ...
# arm A (arm B: its model id and its list prices, and no AVALOKA_DAB_PROMPT_CACHE)
AVALOKA_DAB_REASONING_EFFORT=medium AVALOKA_DAB_PROMPT_CACHE=1 $P run-cell \
  --cell-id or-sonnet55-nohints-t3 --model openrouter/anthropic/claude-sonnet-5.5 \
  --hints no --tuned no --trials 3 --dab-root "$DAB_ROOT" --out "$B/cells/or-sonnet55-nohints-t3" \
  --budget "$B/budget.json" --ledger "$B/ledger.jsonl" \
  --agent-cmd "$PWD/.venv/bin/python $PWD/scripts/avaloka_dab_agent.py" \
  --estimate-high-usd "$EST" --ceiling-usd "$CEILING" \
  --pricing-env AVALOKA_DAB_INPUT_USD_PER_MTOK=2 --pricing-env AVALOKA_DAB_OUTPUT_USD_PER_MTOK=10 \
  --pricing-env AVALOKA_DAB_CACHED_INPUT_USD_PER_MTOK=0.1
```

## Estimated cost, 54 queries

Replayed from the recorded per-call token counts of the earlier gpt-oss-120b and Haiku cells, at list prices as read from the providers' lists
(Sonnet 5.5 $2 / $10 per million tokens, cache read $0.10, write $2.50; gpt-5.6-terra $2 / $12, read
$0.20, write $2.50; gpt-oss-120b on Groq $0.33 / $0.71). These are other models' trajectories, so treat them as a
planning range. The upper figure of the "with caching" range has three times the recorded output tokens.

| arm | 1 trial, caching | 1 trial, none | 3 trials, caching | 3 trials, none |
|---|---|---|---|---|
| Sonnet 5.5 | $7 to $19 | $26 to $41 | $22 to $58 | $78 to $123 |
| gpt-5.6-terra | $9 to $23 | $26 to $43 | $27 to $69 | $79 to $130 |
| gpt-oss-120b | about $3 | at most $4 | about $9 | at most $12 |

## Not settled by this file

* The agent does not send a model's earlier reasoning blocks back with its tool results. All arms are treated the
  same way; whether replaying them would change a score has not been measured.
* The output limit per call comes from the pinned harness policy and includes reasoning tokens for arms A and B. The
  probe records whether any call hits it.
