# Running DataAgentBench by the official protocol

`benchmarks/dab_protocol` wraps the existing DAB harness (`python -m benchmarks.run run dab`)
so that a score can be compared with the upstream leaderboard and audited. It does not
replace the harness; it runs it as a child process and adds what an official, honest
score needs.

Nothing in this change ran a live DAB query. Everything below was tested offline with a
fake DAB checkout and a fake agent (`benchmarks/tests/test_dab_protocol_*.py`), except
where it says otherwise.

## Licence status and what we do with DataAgentBench

We do not ship, bundle or redistribute Berkeley DataAgentBench (DAB) data, or anything derived
from it, in any release. We only evaluate with it: the checkout stays outside this repository,
and we post our own numbers and run configuration, citing the paper (arXiv 2603.20576). We do
not reproduce the maintainers' leaderboard tables or query text.
`tests/contract/test_dab_data_not_redistributed.py` fails if a ground-truth file, a validator, a
DAB description or config, a DAB dataset directory, or a database dump is added to the tree.

Licence status: the DAB repository carries no licence file. The paper says the transformed
datasets are for research use only and the scripts are MIT. Treat the data as research-use only.

A score must state the number of queries used (the repository protocol is 54 queries x 5 runs;
the paper describes 17 datasets and 104 queries), whether hints were used (yes/no) and whether
the prompt is tuned (yes/no).

## The official protocol, as the upstream repository states it

Read from the DataAgentBench checkout (its README and submission rubric, upstream commit
`6ad9d689`). The repository declares no licence, so this section restates the rules in our own
words and quotes nothing.

* Coverage: an official run is five runs of every query over every dataset: 54 queries over 12
  datasets, 270 trials, each with its execution trace. A submission that misses runs or traces
  may be rejected.
* Scoring: pass@1 is the mean over datasets of each dataset's mean per-query pass rate. A missing
  trial and a contaminated trial both count as non-passes.
* Labels every result must carry: whether the up-front prompt is tuned to DAB's task conventions,
  and whether the hinted database descriptions were used.
* Integrity: an agent may read only the sanctioned stores, the question and the database
  description (the hinted description counts as "hints used"). Two kinds of leakage are checked
  in the traces: at run time (downloading answer data; reading a ground-truth file, a validator,
  another run's answers or the query list) and in the prompt (a gold answer or a decisive value
  handed to the agent). The answers in a submission must match the answers in its traces.
* Validators accept the answer anywhere in the text, so a long answer that lists many numbers can
  pass without the agent having found the right one. The protocol runner measures this (see
  "Short and final").

## The source profile, and what it sends

The DAB adapter builds a profile of each query's databases before the mission
(`avaloka/data_agent/source_profile.py`) and **opts in to sending values**: the model, hosted
or local, sees example values, date and id formats and measured join overlaps, because this is
an evaluation over public benchmark data. The product does not do this: its planner gets
table and column names, types and sample sizes only, and only when every model runs locally. `AVALOKA_SOURCE_PROFILE=0` turns the profile off.
A published score should say whether the profile was on; it is computed from the data only and
uses no hint file.

## What this adds to the harness

| Need | Where | What it does |
|---|---|---|
| 5 runs, per-dataset-then-mean scoring, Wilson intervals | `protocol.py` | `pass@1` is the mean over datasets of the mean per-query pass rate (each dataset weighs the same). A missing or contaminated trial is a non-pass; the figure leaving missing trials out is printed beside it. The Wilson interval is on the pooled trials and is labelled so. A result is `official` only for 12 datasets, 54 queries, 5 runs, every trial present once, and a verified sandbox. Anything else prints "PARTIAL: not an official DAB result". |
| Hints and tuned-prompt labels | `protocol.Labels` | Both are required, explicit yes or no (no default). Hints and no-hints scores are kept in separate rows and never pooled. |
| Spend cap | `budget.py` | `budget.json` holds the cap (default 50 USD), the stop line (80%), a per-provider allocation, and what each provider has spent. A cell is refused if spent plus its top-of-band estimate would pass the stop line or the provider's allocation. The harness receives `--max-spend-usd` equal to the smallest of the cell ceiling, the room to the stop line, the provider room and (OpenRouter) the live balance. At the stop line the guard writes `stopped`, appends a ledger entry, exits 4, and refuses everything until the owner acts. |
| OpenRouter balance | `budget.fetch_openrouter_balance` | Re-read before every OpenRouter cell from the key endpoint and the credits endpoint (read-only; the key is not printed or returned). The lower of the two must cover the estimate; an unreadable balance refuses the cell. |
| Groq spend | `cell.cell_spend` | Groq has no balance or usage endpoint. Spend is our own logs (logged token usage times the rate card, cached tokens priced at the full rate, so it is an upper bound) and is labelled `own_logs: not cross-checkable` in every report. A rate card older than 14 days is refused: record a fresh one with `budget-rate`, naming the page it was read from. |
| Isolation | `sandbox.py`, `sandbox_agent.py` | The agent runs under macOS Seatbelt with reads and writes denied on every `ground_truth.*`, `validate.py` (and compiled copy) under the DAB root, earlier runs' logs, the leaderboard and submission folders, `queries.json`, the repository's `.git`, `benchmarks/results` and `docs/benchmarks`, the cell's output folder, the ledger and the budget. Its environment is an allow-list plus the one key its provider needs. |
| Isolation probe | `sandbox.probe_isolation` | Starts a real child the way the agent is started and makes it try to read each protected file and write the ledger. It passes only if every target exists (a refusal of a file that is not there proves nothing), every read is refused, a control file stays readable (so the sandbox is not simply blocking everything), and no stray secret variable reaches the child. A real cell refuses to start unless the probe verifies. |
| Traces with answers | `sandbox_agent.py`, `cell.py` | Each run's model and tool logs are copied beside its answer and the harness record is pointed at the copy. `answers_match_traces` checks a submission against the traces. |
| Leakage detection | `classify.leakage_findings` | Scans the arguments of the agent's tool calls for the rubric's patterns. A flagged trial counts as a non-pass. This **detects**; it does not prevent. |
| Run ledger | `ledger.py` | Append-only, hash-chained, with a head sidecar. Every request, refusal, probe, attempt, trial, infrastructure retry and spend is an entry. There is no update or delete. Editing or removing a line breaks the chain; truncating the tail disagrees with the sidecar; either blocks further appends. It is tamper-evident, not tamper-proof. |
| No undisclosed reruns | `cell.py` | A finished cell cannot be run again without a stated reason (recorded). Output the ledger has no attempt for is refused as an undisclosed earlier run. An infrastructure failure is retried once: each dropped trial is written to the ledger first, and a trial already retried is never dropped again. |
| Stratified subset | `selector.py` | `select-subset`: about 12 queries, one per dataset at 12, chosen with a fixed seed from task ids only (never a question or an answer). |
| Report | `report.py` | Per cell: score and labels, per-dataset table, per-trial table, flips against earlier records, failures by category, cost per run, score per dollar, time, infrastructure errors, and a marker on each section. |

Markers: **measured** (observed under the conditions the label claims), **vacuous** (a
figure exists but cannot discriminate: isolation not verified, a local model's zero cost),
**skipped** (not computed, with the reason), **untraced** (the evidence behind it is
missing or partial).

## Short and final

The agent's final answer should be short and should be the answer. `answer_hygiene` marks a
trial whose answer is over 800 characters or contains more than 8 numbers. The mark does
not change the score (the validator decides); the report counts how many passes came from
answers that could have passed by accident. The runner does not change the agent's prompt.
If a cell changes the prompt to demand a one-line answer, label it `tuned prompt: yes`.

## Failure categories

`classify.classify_trial`, deterministic where it can be, marked where it cannot:

| Category | Method |
|---|---|
| infrastructure (provider, start-up, provisioning, timeout) | deterministic, from the error prefix |
| no answer or limit reached | deterministic, from an empty answer or the termination reason |
| answer formatting | deterministic, only when the validator found no number at all |
| tool errors | deterministic: at least 3 failed calls, and half of them or the last one |
| join key | **heuristic**: a join returned no rows, or the answer says most keys found no match |
| text extraction | **heuristic**: the question plan needs unstructured text |
| anything else (domain knowledge, a wrong filter, a wrong aggregation) | **manual-needed**; a person may record a category, which the report marks `manual` |

The heuristics were written against the earlier traces in `benchmarks/results` and have not
been validated against a labelled set. Treat a heuristic category as a lead. The validator's
message quotes the gold answer, so a published record should pass through
`report.redact_for_publication`; the earlier records in `benchmarks/results` do carry it.

## Running a cell

```bash
# once: the cap, the stop line (80%), the allocations
python -m benchmarks.dab_protocol budget-init --budget B/budget.json --cap 50 \
    --allocate groq=20 --allocate openrouter=20
# record the price you read from the provider's page (a stale card is refused)
python -m benchmarks.dab_protocol budget-rate --budget B/budget.json --provider groq \
    --model openai/gpt-oss-120b --input <usd> --output <usd> --cached-input <usd> \
    --checked-at <YYYY-MM-DD> --source <the page you read>

# the isolation probe against a real checkout (nothing is spent)
python -m benchmarks.dab_protocol probe --dab-root "$DAB_ROOT" --ledger B/ledger.jsonl

# the stage-1 subset
python -m benchmarks.dab_protocol select-subset --dab-root "$DAB_ROOT" > subset.txt

# a cell (the key comes from the caller's environment; no command here reads a secrets file)
python -m benchmarks.dab_protocol run-cell --cell-id groq-gptoss120b-nohints-s1 \
    --model groq/openai/gpt-oss-120b --hints no --tuned no --dab-root "$DAB_ROOT" \
    --out B/cells/groq-gptoss120b-nohints-s1 --budget B/budget.json --ledger B/ledger.jsonl \
    --agent-cmd "<dab-venv python> scripts/avaloka_dab_agent.py" --tasks subset.txt --trials 5 \
    --estimate-high-usd <top of the band> --pricing-env AVALOKA_DAB_PRICING_VERSION=<id> \
    --pricing-env AVALOKA_DAB_INPUT_USD_PER_MTOK=<usd> --pricing-env AVALOKA_DAB_OUTPUT_USD_PER_MTOK=<usd>
```

Exit codes: 0 completed; 3 refused (budget, isolation, duplicate or undisclosed attempt);
4 stopped at the budget stop line (write the report and wait for the owner); 5 the cell ran
but is void as a costed result or failed.

The 12-query subset on the current upstream checkout, with the default seed:

```
dab:DEPS_DEV_V1:1  dab:GITHUB_REPOS:3  dab:PANCANCER_ATLAS:3  dab:PATENTS:2
dab:agnews:3  dab:bookreview:2  dab:crmarenapro:12  dab:googlelocal:2
dab:music_brainz_20k:1  dab:stockindex:2  dab:stockmarket:3  dab:yelp:1
```

## What it cannot do

* **It does not block the network.** The agent must reach its provider and Seatbelt cannot
  filter by host name. A web download of an answer is detected afterwards, in the tool-call
  arguments, not prevented. The agent's `execute_python` tool already runs in a Docker
  container that mounts only its own directory; that is not changed here.
* **Seatbelt is macOS only.** Elsewhere a real cell refuses to start.
* **The prompt-injection check (rubric 2.2) is not automated.** It needs a reader.
* **Groq spend cannot be cross-checked** against the provider, and the OpenRouter figure is
  the harness's flat-rate observation unless corrected from generation ids.
* **Not run against a live agent, database or model.** The isolation probe was run against a
  real DAB checkout (every protected file refused, control readable). The real agent has not
  been run under the sandbox: whether the Mongo and Postgres tooling and the agent's Docker
  use all work under the deny rules is unverified until the first live cell.
* The official score of a cell that does not run all 54 queries five times is partial and is
  printed as such.
