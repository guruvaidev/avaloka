# Avaloka AI 2.0 — Technical User Guide

**Document version 2.0 · Applies to Avaloka 2.0**

---

## About this guide

This guide is for the people who **use** Avaloka: analysts, data scientists,
data engineers, and the platform teams who integrate it. It describes what the
product can do, how to ask it for those things, and how to connect it to the
systems you already run.

It is deliberately separate from `README.md` and `docs/architecture.md`. Those
describe how Avaloka is *built* — the agent graph, the state object, the design
decisions. This describes what Avaloka *does for you*, and assumes no interest
in its internals.

| If you want to | Read |
| --- | --- |
| Use Avaloka's capabilities | **this guide** |
| Follow a hands-on walkthrough of the UI | [USER_GUIDE.md](USER_GUIDE.md) |
| Install it | [INSTALL.md](INSTALL.md) |
| Know what your edition includes | [EDITIONS.md](EDITIONS.md) |
| Understand how it is built | [architecture.md](architecture.md) |
| See what changed in 2.0 | the next chapter, then [releases/2.0.md](releases/2.0.md) and [CHANGELOG.md](../CHANGELOG.md) |
| Call it from code | [api.md](api.md) · [cli.md](cli.md) |
| Deploy it on Kubernetes | [deployment.md](deployment.md) |

### How to read the prompt examples

Avaloka is driven by natural language. Every capability below is shown with the
kind of prompt that invokes it. These are **patterns, not magic strings** — the
phrasing is yours; the examples show the *shape* of a request that works, and
what Avaloka does with it.

> **Convention used throughout:** prompts appear as quoted user input, and the
> notable part of Avaloka's behaviour is described after them. Where a
> capability is gated by edition, that is stated inline.

---

## What is new in 2.0

Avaloka 2.0 is a major release. Where 1.0 was one analysis pipeline behind a
chat, 2.0 is a team of agents whose work you can watch, check and direct, on
infrastructure you run. This chapter lists what changed and where each piece is
specified; it also says, for each, **how a user reaches it on this release**,
because several 2.0 components ship as building blocks before they ship as
screens.

| Area | What 2.0 adds | Reach on this release | Specified in |
| --- | --- | --- | --- |
| Swarm | A mission fans a goal out to clones that each take a data shard; the original merges the results. Open in every edition, capped at 2 clones on OSS and Free, 16 on Professional, unlimited on Enterprise | Swarm page, chat ("swarm this"), `POST /api/swarm/missions`, `avaloka coordinate` | §6.4 |
| Swarm page | Start a mission on a sample or on **your own uploads**; live clone cards, documents, episodes, telemetry. A permanent left-rail entry | Web UI `/swarm` | §6.4 |
| Agent trace | Every agent step, per-agent metrics, and a planner graph drawn from the data operations the plan performed | `GET /threads/{id}/trace`, `/planner-graph?format=json`, UI Agent trace | §6.5 |
| Recovery (replanning) | A failed run is diagnosed and repaired — data or code — within stated limits, with every repair disclosed | Automatic; the question about missing values is asked in chat | §6.6 |
| Code isolation | Model-written code runs in a separate executor with no database or internet route and no secrets | Docker quickstart and Helm analysis path | §7.4 |
| Dataset catalog | Versioned, per-user catalog of every dataset an analysis touches; references `my.<name>` | Chat, `/catalog/datasets`, `avaloka catalog` | §3.6 |
| Large files | 100 MB per uploaded file; larger data is read through cloud connections, including S3-compatible stores such as SeaweedFS or MinIO set as AWS S3 with a Custom Endpoint URL, and Ray jobs use the same endpoint | Cloud connections; Helm install | §3.7 |
| Memory | Scoped per conversation, dataset or user; embeddings computed locally by default | Automatic | §6.2 |
| Models | Provider routing unchanged; the local provider's default model is IBM Granite 4.0 3B; a local model never gets a cloud backup | `INFERENCE_PROVIDER=local` | §8.6 |
| Operations | No LangGraph server by default; multi-architecture images tagged `:2.0.0`; chart 2.0.0; SeaweedFS replaces MinIO as the chart's object store; OOM recovery and an autoscale policy | Deployment | [deployment.md](deployment.md) |
| Instant Analysis | One question about one upload, answered by tested recipes with every figure computed by code; reachable from the **Ask** page and `POST /api/instant` | Web page and API | §6.7 |
| Building blocks | The 112-skill catalogue, the data agent, the what-if sliders, connector contract, benchmark harness | Python libraries and benchmarks, not screens | §8.7 |

---

## 1. What Avaloka is

Avaloka is an **AI-native data platform**. You point it at data and describe
what you want in plain language; a team of specialised agents samples and
profiles the data, plans the work, writes and validates the code, executes it —
locally or on a distributed cluster — trains models, serves predictions, and
keeps every artifact.

Three properties distinguish it from a chat assistant that writes code:

**It runs the work, it does not just describe it.** Generated code is validated
against the real schema and executed; you receive results and artifacts, not a
snippet to paste.

**Every number is measured.** Avaloka does not estimate figures it has not
computed. If the evidence does not contain an answer, it says so rather than
producing a plausible one.

**Conclusions are checked, not just produced.** An evidence layer screens data
for leakage before training, evaluates models against a mandatory baseline, and
checks the narrative against the computed numbers before you see it.

### The unit of work: a thread

Work happens in a **thread** — a conversation bound to one or more datasets.
Threads hold history, preferences, and produced artifacts, so later requests can
refer to earlier ones ("the cleaned dataset from before"). Threads are listed,
resumed, and deleted through the UI or the HTTP API (`GET /threads`,
`DELETE /threads/{id}`). **Neither command-line tool manages threads** — the
`avaloka` CLI runs self-contained missions over a file, and
`app.interfaces.cli.main` plans and prices a workload. The only thread-aware CLI
flag is `viz --planner-graph THREAD_ID`, which fetches one thread's graph from a
running API.

---

## 2. Getting started

```bash
./scripts/install.sh                  # open source
./scripts/install.sh --check          # what does my install resolve to?
```

Then either open the web UI, or drive it over HTTP:

```bash
# Every non-public route needs a bearer JWT; see api.md for how to mint one.
AUTH="Authorization: Bearer $AVALOKA_JWT"

curl -X POST $AVALOKA_API/threads -H "$AUTH"
curl -X POST $AVALOKA_API/api/upload -H "$AUTH" \
     -F file=@app/sample_data/salaries.csv
curl -X POST $AVALOKA_API/threads/$THREAD/messages -H "$AUTH" \
     -H 'content-type: application/json' \
     -d '{"role":"user","content":"What is in this dataset?"}'
```

The message field is `content`, not `message` (`MessageCreateIn`,
`app/api/schemas.py:173`). An unauthenticated request gets `401`, not a result, and it gets it before the
body is validated. The public routes are `/health`, `/version`,
`/api/capabilities`, `/analytics/config` and the local sign-in routes. On a
hosted deployment `/openapi.json`, `/docs` and `/redoc` need a login too.

**How the web app signs in.** A hosted or organisation workspace uses an
emailed magic link and has no passwords. A single-user self-hosted install
(`AVALOKA_AUTH_MODE=local`) has one local account with an email and a generated
password; local mode is refused unless `AVALOKA_DEPLOYMENT=self_hosted`, the
edition is not `free`, no `SUPABASE_URL` is set and the secrets are long enough,
and the server will not start otherwise. `GET /version` reports `2.0.0`.

Full installation instructions, including edition licensing, are in
[INSTALL.md](INSTALL.md).

---

## 3. Data capabilities

The thirteen capability areas below are the product's functional surface, and
they are the thirteen batches (`F1`…`F13`) of the `v4` prompt suite. The
examples here are drawn from `tests/prompt_suite/suites/`, which holds **245
items across four suites** — `v4` 86, `v2` 96, `v1` 44, and an opt-in `heavy`
suite of 19 entire-dataset items that is k8s-only. They are requests Avaloka is
exercised against; a suite item is not by itself proof that a given run
succeeds. The runner and its caveats are in
`tests/prompt_suite/README.md`.

### 3.1 Ingestion and catalog

Bring data in, and know what you have.

**Local upload.** Drop a file through the UI or `POST /api/upload` (**100 MB per file**; larger data is read through a connection, §3.7). Avaloka
detects format and delimiter, samples the file, and registers it in the thread's
catalog under a name you can refer to later.

**Register data already in place.** For data that should not move, register it
where it lives — `POST /api/register-existing-folder` for a directory,
`POST /api/register-existing-storage` for an object-store prefix. Avaloka reads
it in place; nothing is copied.

**Multi-file upload.** Files uploaded together are grouped, so a set of related
extracts is one catalog entry rather than a scatter of UUIDs.

> "Register my Postgres database"
> "Use the housing.csv I uploaded earlier"
> "List my datasets"

**Supported formats**

The server decides what an upload accepts and publishes the list in
`GET /api/capabilities` (`features.upload_formats`), which the web app reads.

| Category | Upload formats |
| --- | --- |
| Tabular text | CSV, TSV, delimited text (delimiter sniffed) |
| Spreadsheets | Excel (`.xlsx`, `.xls`) — the upload path reads the longest sheet of a workbook |
| Structured | JSON, JSON Lines (`.jsonl`, `.ndjson`), XML |
| Columnar | Parquet, Avro, ORC |
| Documents and media | PDF, images (JPEG, PNG, TIFF, BMP, WebP), video (MP4, MOV, MKV, AVI, WebM, M4V; not on the Ray image) |

A format the platform knows but cannot take as a single upload — Apache
Iceberg, Delta Lake, Hudi, Lance, Paimon, MCAP, WARC, WebDataset, Hugging Face —
is listed as *deferred* with the reason, not silently missing. Iceberg and
Delta come in by **registering the folder** (`/api/register-existing-folder`)
rather than uploading a file; they are read through the Daft sampling path. A
compressed or binary payload under a `.csv` or `.tsv` name is refused with a
`422`.

**The per-file limit.** One uploaded file may be up to **100 MB**
(`AVALOKA_MAX_UPLOAD_FILE_BYTES`, `app/core/plan_limits.py`). That holds on every
deployment; on a machine you run yourself a smaller bound applies if free disk
or memory is lower, and the refusal says which, and an administrator can raise
the limit. On a hosted plan a request is further capped at **10 files and 200 MB**
(`AVALOKA_MAX_UPLOAD_FILES`, `AVALOKA_MAX_UPLOAD_TOTAL_BYTES`), and the Free plan
at 100 MB in total (`AVALOKA_FREE_MAX_TOTAL_BYTES`). A refusal is `413` with a
structured body, and the web app checks `GET /api/limits` before it uploads. The
limit is on uploading; reading a larger file through a cloud connection is not
restricted (§3.7).

### 3.2 Discovery and profiling

Understand a dataset before doing anything to it. This is usually the first
request in a thread, and Avaloka volunteers much of it unprompted.

> "What's in this dataset? Give me the schema with types and one example value per column."
> "How many rows are there, and which columns have missing values and how many?"
> "What fraction of records have a cabin recorded?"

You get: row and column counts, per-column types, null counts and percentages,
cardinality, distribution summaries for numeric columns, top values for
categorical ones, and a data-quality report flagging high-missingness columns,
constant columns, and duplicate rows.

**Correlations** are computed across numeric columns, so "what relates to what"
is answerable immediately.

Profiling runs automatically on upload — sample, profile, then explain — and
produces a **readiness briefing** before you have asked anything:

| Element | What it gives you |
| --- | --- |
| Score and reasoning | A readiness score, and why it is what it is |
| Key Relationships | Column pairs expected to move together |
| Red Flags | Problems to know about *before* you trust a result |
| Quick Wins | Small clean-up steps worth doing first |

This is the cheapest quality gate in the product: reading Red Flags before
running an analysis prevents most of the results people later have to throw
away.

### 3.3 Data transformation

Clean, reshape, and derive — described in business terms, not code.

> "Fill the missing total_bedrooms with the column median and tell me how many rows you fixed."
> "Add two engineered columns: rooms_per_household = total_rooms/households and bedrooms_per_room = total_bedrooms/total_rooms. Show 5 rows."
> "Impute Age with the median age of each Pclass × Sex group, then report how many were filled and the new overall median."
> "Drop rows where the target is null and tell me how many that removed."

Transformations produce a **new named dataset** in the thread rather than
mutating the source, so a later request can refer to "the cleaned dataset" and
the original remains intact. Avaloka reports what it changed and how much —
"filled 207 rows" rather than "done".

The generated code is available: `GET /analysis/{id}/code`, and exporting it is
open in every edition.

### 3.4 Analytics and statistics

Aggregate, rank, and quantify.

> "Which 5 columns correlate most strongly with median_house_value? Values included."
> "Average median_house_value by ocean_proximity, highest first, with row counts."
> "Min, max, median, p90, p99 of median_income."
> "Fraud rate by ProductCD, and tell me whether the difference is significant."

Avaloka is built for **actionable intelligence, not just charts**: group-bys,
distributions, percentiles, correlation structure, segment comparisons, and
hypothesis tests. Where a statistical claim is made, the test and its
assumptions are stated — an unsupported significance claim is flagged by the
evidence layer before it reaches you (§7).

### 3.5 Fidelity and scale — sample versus full

This is the concept most worth understanding, because it governs both accuracy
and cost.

For responsiveness, Avaloka profiles and explores on a **sample**. When a number
must be exact, it runs against the **entire dataset**.

> "How many distinct aisles are there?"        → fast, sampled
> "Now compute that on the entire dataset."    → exact, full scan

**Avaloka always tells you which it did.** A figure computed on a sample is
labelled as such. This matters: a sampled distinct-count is an estimate, and
presenting it as exact would be a wrong answer delivered confidently.

Entire-dataset execution and distributed (Ray) execution are **cost-gated**: open
on self-hosted installs where the compute is yours, capped on Avaloka-hosted
plans. See [EDITIONS.md](EDITIONS.md).

### 3.6 The dataset catalog

Avaloka keeps a per-user **catalog** of every dataset an analysis touches: an
upload, a table read through a connection, an analysis output. Each entry has
typed columns and a **version**; a new version is recorded only when the schema
fingerprint or the source's own version marker (an object's ETag, for example)
changes, and each analysis pins the version it used. A connector read feeds the
catalog too, with a lineage edge from the source that never carries query text.

References: `my.<name>`, `my.<name>@<version>`, `analysis:<id>`.

> "List my datasets."
> "Use my.sales_2024@2."
> "What did we find about fraud rates in earlier analyses?"

| Surface | What it does |
| --- | --- |
| Chat | `find_datasets` searches names, tags, terms and analyses; `use_dataset` binds a reference to the turn as if freshly uploaded. A dataset whose copy Avaloka no longer holds is named, not bound |
| HTTP | `GET /catalog/datasets?kind=&q=&since=&limit=` (limit 1–500), `GET /catalog/datasets/{id}`, `GET /catalog/resolve?ref=`, `DELETE /catalog/datasets/{id}` (forget: versions, terms, lineage and column digests go; the reply says which copies it could not reach), `POST /catalog/datasets/{id}/share` |
| Command line | `avaloka catalog list | show | use | forget`. Local by default (SQLite under `~/.avaloka/catalog.db`, needs the `sources` extra); `--server URL --token T` (or `AVALOKA_API_URL`, `AVALOKA_API_TOKEN`) uses a server. `avaloka analyze` registers the file it reads and accepts a reference in place of a path |

Privacy: a locator carries names and ids only; a key or value that looks like a
credential is refused; catalog telemetry carries kinds, outcomes and size
buckets, never a name. **The personal catalog is open in every edition. The
shared catalog is declared for Enterprise, and its share route answers `501`
("not available in this build yet") even there.** There is no catalog page in
the web app; the Datasets and File History lists draw on it.

### 3.7 Large files and your own object store

Upload takes files up to 100 MB. Larger data stays where it lives and is read
through a **cloud connection**, which is not limited to 100 MB.

1. **Create the connection.** In the web app, the Database page's Cloud tab →
   New Connection; over HTTP, `POST /api/cloud-connections` with `provider`
   `aws`, `gcp` or `azure`. S3 and Azure need an access key; GCP needs a service
   account JSON. Keys are sealed with AES-GCM under `DB_ENCRYPTION_KEY` before
   they are stored; the call answers `503` if that key or the workspace
   database (Supabase) is missing. **The single-user Docker quickstart has no
   Supabase and no object store, so it has no cloud connections.**
2. **Register or browse the data.** `POST /api/register-existing-storage` for an
   object-store prefix, `POST /api/register-existing-folder` for a partitioned
   table. Large objects run as background jobs.
3. **Routing.** By size: up to 100 MB the file is read whole and analysed
   locally; from 100 MB to 10 GB portfolio samples are used, and the job goes to
   Ray only when a cloud connection is bound; at 10 GB and above the entire
   dataset runs on Ray when a connection is bound. A fidelity you ask for is
   never overridden.

**SeaweedFS and MinIO.** Any S3-compatible store is connected **as AWS S3 with a
Custom Endpoint URL** set to its S3 address. The endpoint is honoured when the
bucket is browsed, when an analysis runs on the API server, and in jobs on the
Ray cluster (`AWS_ENDPOINT_URL`, `AWS_ENDPOINT_URL_S3` and `S3_ENDPOINT_URL` are
set in the job's environment; real AWS connections carry no endpoint and are
unchanged). The address must be reachable from the cluster, not only from a
browser.

The Helm chart ships a SeaweedFS (`seaweedfs.enabled`, S3 on port 8333, bucket
`avaloka`, a 20 Gi volume kept on uninstall) for uploaded datasets, MLflow
artifacts, Ray dataset reads and Ray Train checkpoints. A cloud backend set in
`config.storageBackend` takes precedence over it. MinIO remains only as a
disabled rollback.

**Partitioned Parquet on Ray.** A folder registered as one table is read as
`<folder>/**/*.parquet`: the job expands the glob, counts rows from every file's
footer across the workers, turns `key=value` directories into columns and
analyses the first rows in file order, reporting that the result is a sample.
Iceberg folders are registered but not read by Ray jobs.

**The Ray image.** Jobs run on the Avaloka Ray image (`avaloka-ray`), which holds
the `avaloka` package and the libraries its loaders need — CSV, Parquet, JSON,
PDF, images and directories — and installs nothing when a job starts.
`AVALOKA_RAY_IMAGE` (chart: `ray.image`) replaces it. **Video is not supported
on that image** (its decoder, FFmpeg, is LGPL-licensed and is left out), and a
video dataset is told so.

---

## 4. Machine learning

### 4.1 Model planning

Avaloka proposes before it trains. Ask for a model and you get a plan — task
type, features, target, preprocessing, split strategy, and evaluation approach —
which you can amend in conversation.

> "Set up a model to predict median_house_value from median_income, housing_median_age, total_rooms, population. 3 epochs. Plan only — don't train yet."
> "I want to predict Survived using Pclass, Sex, Age and Fare. Show the plan first."
> "Add SibSp as a feature too."
> "Change it to 5 epochs."

The plan is a conversational object. Amending it does not restart the thread.

### 4.2 Training execution and the model registry

> "Looks good — go ahead and train it."
> "Change it to 5 epochs and train it now."

Training runs locally or on a Ray cluster depending on size and configuration.
Before a model is fit, the **integrity screen** runs (§7.1); if it finds
target leakage, training is blocked rather than producing a model with an
excellent, meaningless score.

Every run is registered: `GET /api/models` lists them,
`GET /api/models/{run_id}` returns metrics, parameters, and artifacts. Results
include cross-validated metrics and a comparison against a mandatory trivial
baseline — a model that does not beat the baseline is reported as such.

*ML training and inference are **cost**-gated, not commercial.* Both are granted
in `OSS_CAPABILITIES` (`app/core/editions.py:148-149`): the Model Training Agent
ships in the open-source distribution and a self-hosted operator trains and
serves on their own hardware with no cap. What the gate governs is what a
*hosted* plan may spend on training compute (`GATE_REASON`,
`app/core/editions.py:127-128`). What is commercial is dispatching that work to
managed cloud infrastructure Avaloka provisioned — `cloud_provisioning` plus
`scheduled_delivery`.

### 4.3 Inference and serving

> "Deploy this model for predictions."
> "Score these 500 rows against the model I trained."
> "Stop the inference service."

`POST /api/models/{run_id}/configure-inference-service` stands up an endpoint;
`POST /api/models/{run_id}/inference` scores records;
`POST /api/models/{run_id}/stop-inference-service` tears it down. Serving scales
to zero when idle so a deployed endpoint does not bill continuously — the
default is **two hours** without a request, `INFERENCE_IDLE_TIMEOUT_S`
(`app/agents/mta_v2/inference_autoscale.py:58`). The first request after a
scale-down brings back one warm replica, so expect a cold start on it.

---

## 5. Visualization

> "Histogram of median_income with a sensible bin count."
> "Bar chart: survival rate by Pclass."
> "Scatter of median_income vs median_house_value with a trend line."

Chart type, binning, and axes are inferred from the data and the question.
Visuals are artifacts of the thread, retrievable via
`GET /api/assets/{session_id}`.

**Five chart types are produced:** `bar`, `line`, `pie`, `scatter`, `histogram`
(`app/agents/visualization_agent.py:503`). There is no heatmap renderer — a
prompt asking for one will come back as something else, so do not plan around
it. If an LLM key is configured the agent proposes specs; without one it falls
back to a heuristic policy and still produces charts.

Charts also appear **without being asked for**: every upload and every analysis
that produces a dataset refreshes an automatic set of **up to five** charts
chosen to explain the data in front of you (`MAX_TOTAL_CHARTS = 5`,
`app/agents/visualization_agent.py:245`; the per-category sub-caps are 2
distribution, 2 relationship, 1 category). Fewer than five is normal — a narrow
dataset yields fewer. Asking a chart-shaped question steers what gets rendered.

---

## 6. Automation and continuity

### 6.1 Scheduling

> "Every Monday 9am, recompute the fraud rate by ProductCD and store the result."
> "List my scheduled tasks."
> "Stop the weekly fraud job."

Scheduled work is managed through `GET /tasks`, `GET /tasks/{id}/status`,
`GET /tasks/{id}/runs`, and `DELETE /tasks/{id}`. Each run is retained, so a
scheduled analysis has history rather than only a latest value.

*Scheduling is cost-gated; scheduled delivery of results is commercial.*

### 6.2 Memory, preferences, and history

Avaloka remembers within a thread.

> "Preference: always include row counts in any table you show me."
> "What did we find about fraud rates in earlier analyses?"
> "Use the cleaned dataset from before."

Stated preferences persist and are applied to later answers. Prior findings are
retrievable, so a thread accumulates context rather than restarting each turn.

Four things are retained: your **dataset's structure**, so you do not
re-describe it each prompt; your **working style**, accumulated quietly as you
work (that you prefer medians, say, or always exclude nulls); **anything you
explicitly ask it to remember**; and your **past results**, which can be reused
rather than recomputed.

Explicit memories are **protected — newer memories never crowd them out.** A
preference you stated once holds for the thread rather than decaying as context
fills.

**Scope (2.0).** What a memory means decides where it is kept, and the
decision is made when it is written, deterministically, with no model at read
time: a *preference* (answer style, units, chart type, code style) belongs to the
user; a *domain* fact (a column's meaning) belongs to the dataset; anything else
is a *task* memory that belongs to the conversation. A fresh conversation
therefore cannot pick up another conversation's instruction, which 1.x could.
Deleting a conversation deletes what it learned. After an upgrade from 1.x
learned memory starts empty: rows written under the old keys are never read,
nothing is migrated, and Redis entries expire within seven days.

**Where it lives.** Remembered schemas are in Redis and style signatures in
Chroma. **Layer 4**, recall of similar past insights by vector search, is a
pluggable backend that is **off by default** (`MEMORY_L4_BACKEND=none`; chart
`memory.l4Backend`): recall returns nothing, a live analysis returns
`memory_hints: null`, and the forget flows report that no Layer 4 backend is
configured. `MEMORY_L4_BACKEND=pgvector` stores it in a PostgreSQL database with
the `vector` extension: by default a separate pgvector Postgres the chart deploys
for it (`memory.l4Backend=pgvector`), or one you supply
(`memory.pgvector.externalUrl`). Do not point the main Postgres volume at a
pgvector image; see [upgrade-l4-pgvector.md](upgrade-l4-pgvector.md). **Milvus
and `pymilvus` are removed**; data an older install kept in Milvus is not read
any more.

**Embeddings are local.** `EMBEDDING_PROVIDER` defaults to `local` (a bundled
sentence-transformer; `all-MiniLM-L6-v2`, 384 dimensions). OpenAI is used only
with `EMBEDDING_PROVIDER=openai` **and** `EMBEDDING_OPENAI_API_KEY`; the chat
key is never read for embeddings, and `auto` is deprecated and means `local`.
Opting in sends memory text, including table and column names, to OpenAI.

### 6.3 Plan graph and job summaries

Before running a multi-step job, Avaloka can render the execution plan as a
graph — `GET /threads/{thread_id}/planner-graph` — so you can inspect the path
before committing to it. After a job, a summary describes what ran, what it
produced, and what it cost.

### 6.4 The swarm

A **swarm mission** takes a goal and a dataset, starts several clones of
Avaloka that each run the same analysis on a shard of the data, and merges what
they return into one answer with a report.

**Reaching it.**

| Way in | How |
| --- | --- |
| Swarm page | `/swarm` in the web app (left rail). Fields: Dataset, Goal, Kind (`analyze` or `train`, with Target column and optional Metric), Clones. The dataset list holds the six bundled samples and, under *Your uploads*, your own uploaded datasets; the page opened from an analysis also offers *This analysis* |
| From an analysis | Agent trace → Swarm tab → *Run a live swarm on this dataset* |
| Chat | "swarm this: …", "clone yourself", "send in the team", "fan out"; "check on the swarm" reports status. The chat waits up to 60 s (`AVALOKA_CHAT_SWARM_TIMEOUT_S`) and, if the mission finishes in that time, adds a second message with the merged findings; otherwise the mission keeps running |
| HTTP | `POST /api/swarm/missions`, `GET /api/swarm/missions`, `GET`/`DELETE /api/swarm/missions/{id}`, `…/records`, `…/clones/{clone_id}`, `…/episodes`, `…/telemetry`, `…/understanding` |
| Command line | `avaloka coordinate DATA --goal "…" [--swarm N] [--kind analyze|train] [--target T] [--metric M] [--budget USD] [--output DIR] [--verbose] [--debug]` |

**Mission source** is one of: a bundled sample (`{"sample": name}`: churn,
salaries, healthcare, youtube, football, taxi), an uploaded dataset of the
caller's own (`{"dataset_id": id}`, owner-only, registered datasets excluded),
an analysis the caller owns (`{"thread_id": id}`), or a server path
(`{"path": …}`, disabled unless `AVALOKA_SWARM_ALLOW_PATHS=1`). A mission is
visible only to its owner; another user's mission is a `404`.

**Clone cap, by edition.** Enforced where clones are dispatched
(`avaloka/swarm_limits.py`), not in the interface:

| Edition | Clones per mission |
| --- | --- |
| OSS, Free | 2 |
| Professional | 16 |
| Enterprise | unlimited |

A request above the cap is capped and announced, not refused. Without the
commercial package installed, Professional and Enterprise resolve to the OSS
limit whatever `AVALOKA_EDITION` says. With no count asked, the CLI and the API
size the swarm from the data (`ceil(rows / 25,000)`, `ceil(bytes / 64 MiB)`,
clamped to 2–64); the web page always sends an explicit count and caps it at 16.
Clones run on the machine Avaloka runs on; there is no cluster fan-out.

`avaloka coordinate` writes `swarm_trace.json`, `swarm_trace.jsonl` (flushed per
record), `goal_analysis.json`, `executive_report.md`, `coordination.json`,
`understanding.jsonl` and `understanding_egress.json`. Missions are held in
Redis under the session TTL (at most 64 in memory); without Redis a restart
loses them.

### 6.5 Agent trace

Every analysis records its agents' steps. The record is addressed per thread:

| Route | Returns |
| --- | --- |
| `GET /threads/{id}/trace?turn=` | Every step of the caller's analysis — decisions, calculations, inference, hand-offs — with per-agent timings, tokens and outcomes, the turns, and the swarm limits |
| `GET /threads/{id}/planner-graph?format=json&turn=` | A typed graph of agents, decisions, **data operations**, checks and evidence for one recorded turn. The default `format=png` is the older rendered image |
| `GET /api/agent-metrics` | Per-agent calls, latency, tokens, cost, outcomes and retries across the caller's analyses |

All are owner-only and open in every edition. In the web app, **Agent trace** on
an analysis opens a panel with *Planner graph*, *Steps*, *Agents* and *Swarm*
tabs and an *Open full page* link to `/agent-trace`. Cost shows how many calls
were *unpriced* when a model has no price on file.

Storage: the last 25 turns per thread, 1.5 MB per turn, held in Redis for the
session TTL; deleting a thread's history deletes its trace. **Egress is
metadata only**: a trace can hold column names and values and stays in your
deployment; the per-clone telemetry route returns exactly what telemetry would
send, and sends nothing.

### 6.6 Recovery (replanning)

When generated analysis code fails on the full data, the `replan` node — shown
in the trace as **Recovery** — tries to recover instead of returning the error:

1. **Diagnose**, deterministically (exception class, message, a profile of the
   data it touched). Only if no rule matches is a model asked, and only to pick
   from a closed list.
2. **Repair** one of two ways. A **data step** picks one repair from a closed
   list — `coerce_numeric`, `parse_datetime`, `impute`, `exclude_rows` — and
   applies it to a per-turn copy; the source dataset is never written, and the
   same code runs again. Or a **code fix**: the coder gets the error and the
   prior code, and the fix must pass the validators again.
3. **Stop** with a plain account when the cause is memory, a time limit, an
   unreadable file, a limit that would be exceeded, an oscillating repair, or
   spent attempts.

Every repair is disclosed in the reply, one sentence each. If missing values are
in the column the calculation measures, Avaloka **asks** whether to fill them
with the median or leave them out, and waits (the pending question lasts 24 h).
A scheduled, background or non-interactive run is not asked; it uses
`AVALOKA_REPLAN_MEASURED_CHOICE=median|leave_out`.

| Variable | Default | Meaning |
| --- | --- | --- |
| `AVALOKA_REPLAN_MAX_ATTEMPTS` | 3 (max 5, `0` turns recovery off) | Attempts per turn |
| `AVALOKA_REPLAN_MAX_IMPUTE_SHARE` | 0.10 | Ask before filling a column more than this missing |
| `AVALOKA_REPLAN_MAX_EXCLUDE_SHARE` | 0.05 | Ask before leaving out more than this share of rows |
| `AVALOKA_REPLAN_MAX_COLUMNS` | 5 | Columns repaired in one turn |
| `AVALOKA_REPLAN_BUDGET_S` | 120 | Extra wall time |
| `AVALOKA_REPLAN_MAX_LLM_CALLS` | 6 | Model calls |

**Scope.** Local and executor runs only. Ray, Kubernetes and scheduled runs are
not routed through recovery. Telemetry carries closed vocabularies and counts,
never columns, values or error text.

---

### 6.7 Instant Analysis: one question, one report

`POST /api/instant` (`app/api/instant.py`) takes `{dataset_id, question,
clarify?}` for one of the caller's own uploads and answers
`{status: "ready", run_id, recipe}`; `GET /api/instant/{run_id}` returns the run
(`verdict`: `pass`, `qualified`, `ask` or `refuse`, the report, the question
back or the refusal, and the download links), and `/export.html`, `/report.md`
and `/notebook.ipynb` are the downloads. The **Ask** page and the report page at
`/instant/{run_id}` are its screens. A user sees another user's run or dataset
as a 404.

What runs (`avaloka.recipes.ask`): the file is read under a budget (online lane
defaults: sampled above 100,000 rows or 50 MB, refused above 5,000,000 rows or
1 GB, 512 MB of DuckDB memory, 2 threads, 60 seconds; override with
`AVALOKA_RECIPE_MAX_ROWS`, `_MAX_BYTES`, `_SAMPLE_ROWS`, `_MEMORY_LIMIT`,
`_THREADS`, `_WALL_CLOCK_S`, `_SEED`). Column roles are inferred, then fixed
cue patterns choose one of the ten recipes. A confidence of 0.8 or more is used
as is. Below it, a model may break the tie between at most three candidate
recipes, in at most two attempts, and its reply must parse into the closed
vocabulary or it is discarded. The model call is made only when the inference
provider runs on hardware the deployment owns (`serves_locally`: the local
provider); with a hosted provider no model is called and the rules decide, ask
a question back, or refuse. `AVALOKA_INSTANT_INTENT_MODEL=off` disables the model (`AVALOKA_INSTANT_MODEL` overrides which model the INSTANT agent uses; the default is the small tier, gpt-oss-20b). The model gets one attempt of at most eight seconds (`AVALOKA_INSTANT_INTENT_TIMEOUT_S`), outside the analysis's own clock; a stall falls back to the rules. On a file too large to read whole, a total of a measure (trend, period comparison, segment) is scaled up from the sample and the report says it is an estimate; a sampled trend of a total reports no typical period-to-period move. A question that asks for an average or mean per period is answered with a mean, not a total
everywhere. The model receives the question, the column names and their roles,
never a row. Every figure comes from DuckDB, SciPy or statsmodels, the report
is checked (schema, evidence match, no number outside the evidence) before it
is returned, and a report that fails the check is refused as `internal`, not
shown. A two-part question and a question no recipe fits are refused as
`unsupported_question`. `duckdb` is a requirement of the application image.

How well the rules and the model choose, measured once: on the 129 golden
questions in the repository, the rules alone choose the right recipe for 126
and Granite 4.0 3B, asked about every question with all ten recipes offered,
for 110 (6 replies did not parse and were discarded). Used as designed, the
model is asked only about the ambiguous questions (26 of the 129) and adds
about one correct choice to the rules'. These questions are the ones the rules
were written against, so real wording will do worse. The figures cover the
recipe id only, not the column names the model returns, were measured on one
machine at temperature 0, and say nothing about the quality of whole answers.

A run is one JSON object (and one notebook) under a per-user key in the same
blob store the uploads use (S3-compatible, GCS or Azure), so any API pod can
read it back; another user's run id is unknown to you. Only a single-process
development install without object storage keeps runs on local disk
(`AVALOKA_INSTANT_DIR`, default the system temporary directory). This path has
not been checked against a real S3 or SeaweedFS bucket. Not in this release:
saved-report lists, share links, payment, the what-if sliders on the Ask page,
and hand-off of an unmatched question to the code-writing agents.

## 7. Trust: how Avaloka checks itself

An analytics platform that is confidently wrong is worse than one that fails
loudly. Three mechanisms run automatically.

### 7.1 Integrity screening (before training)

Six checks run before a model is fit:

| Check | Catches |
| --- | --- |
| Target in features | The target column left among the inputs |
| Target correlation ≥ 0.98 | A feature that is a near-copy of the target |
| Duplicate rows across splits | Memorisation scoring as generalisation |
| Identifier-like features | High-cardinality keys that will not exist for new entities |
| Temporal leakage | Training on rows that postdate the test period |
| Constant / near-constant features | No signal, distorted importance |

These are the six `check_*` functions in `app/agents/integrity_agent.py:115-219`,
and the correlation threshold is `LEAKAGE_CORRELATION_THRESHOLD = 0.98`
(`app/agents/mta_v2/training_docker_image/src/data_integrity.py:16`). Findings
are reported with a `safe_to_train` verdict
(`app/agents/integrity_agent.py:88`), and a BLOCKER finding blocks training.
Target leakage is the most common silent failure in automated data science: a
leaking model reports excellent metrics and fails in production.

### 7.2 Evaluation with a mandatory baseline

Every model is cross-validated with the splitter the data actually requires —
time series get `TimeSeriesSplit`, grouped data gets `GroupKFold`, and
everything else `StratifiedKFold` or `KFold` — and the choice is recorded with
its reason (`choose_splitter`, `app/agents/evaluation_agent.py:184-190`). Every result is scored against a trivial
baseline, and **"beats baseline" requires clearing fold-to-fold noise**, not
merely a higher mean.

This is why 94% accuracy is not automatically good news: if 95% of rows are one
class, a majority-class predictor does better, and Avaloka says so.

### 7.3 Claim verification (before you see the answer)

The narrative itself is checked against the computed evidence for causal
overreach, invented numbers, contradictions with the metrics, absolute language,
and unsupported significance claims. The check is deterministic — no model is
asked to grade another model's honesty, so the check cannot itself hallucinate.

### 7.4 Generated-code isolation

Code a model writes — the coder's analysis script, the validator's sample check,
a transfer's sample preview — runs in a separate **code executor**
(`app/executor`), not in the API process. The executor has no route to your
databases or the internet, no secrets in its environment (no `DB_ENCRYPTION_KEY`,
provider keys, auth secret or `REDIS_URL`), and runs as a non-root user on a
read-only root filesystem with all capabilities dropped and one script at a
time. The API sends the script and exactly the files it needs and takes one file
back. **A configured executor that is unreachable is an error; there is no
fallback to running locally.**

| Deployment | Executor |
| --- | --- |
| Docker quickstart | On; its network is internal and shared only with the API |
| Helm chart | On by default (`executor.enabled`), default-deny egress |
| `executor.enabled=false` | The script runs in a child process with a scrubbed environment |

**Not isolated in 2.0:** analysis jobs routed to KubeRay workers (they run with
the worker's network); the Ray and docker data-transfer runner, whose transform
runs beside the source and destination connection strings; `execute_code_on_k8s`;
and the SSH execution path. A deployment that uses them runs generated code with
the reach it had in 1.x. A separate execute service for the Kubernetes path
exists (`executeService`) and is off by default. Edition: not gated.

---

## 8. Integration capabilities

### 8.1 Data sources

| Type | Supported |
| --- | --- |
| Object storage | Amazon S3, Google Cloud Storage, Azure Blob Storage |
| Databases — query and register | PostgreSQL, MySQL, SQLite, SQL Server, Oracle, MariaDB, MongoDB |
| Databases — transfer target | PostgreSQL, MySQL |
| Local | Filesystem paths, direct upload (100 MB per file; on a hosted plan also 10 files and 200 MB per request) |
| URLs | Direct HTTP(S) sources |

> **Registering a database and transferring into it are different capabilities.**
> **Seven** engines can be registered and queried — `SUPPORTED_DB_TYPES`,
> `app/mcp_server/customer_dbs.py:38` — while transfers target PostgreSQL and
> MySQL only (`_DB_TYPES`,
> `app/agents/data_transfer_agent/data_transfer_agent.py:52`). Plan a migration
> around the second list, not the first.

Connections are registered once and referred to by name:

```
POST /api/database/connect              register a database connection
POST /api/v1/database/query             query it directly
POST /api/database/tables-to-analysis   pull tables into a thread
GET  /buckets/list                      list object-store buckets
```

Cloud, MCP and GitHub credentials are encrypted at rest under `DB_ENCRYPTION_KEY`
(`POST /api/mcp-connections/{id}/encrypt` · `.../decrypt`) and redacted from
logs and generated code. Database passwords are encrypted at rest under
`DB_ENCRYPTION_KEY` too, and sent to the MCP server sealed, never in plaintext;
a password typed into the chat is sealed the same way before it is stored. The
API opens a password in process only to run a transfer. `DB_ENCRYPTION_KEY` is
generated on first install and kept (see [INSTALL.md](INSTALL.md), Configuration).

*Database and cloud connectors are commercial capabilities; file connectors are
open in every edition.*

### 8.2 The Data Transfer Agent

Move data between systems by describing the move. Four directions are supported:
cloud-to-cloud, cloud-to-database, database-to-cloud, and database-to-database.

> "Transfer aisles.csv from the instacart-mba connection to the walmart connection under transfers/aisles_copy.csv."
> "Move my cleaned housing dataset to the nyc-taxi bucket connection."
> "Load the customers table from Postgres into the analytics warehouse."

The agent deduces schema, handles format conversion, and validates the transfer.
Large transfers run distributed. Cross-account and cross-cloud moves are
supported where both connections are registered.

**Either end of a transfer can be any database you connected, and only one you
connected.** The onboarding API's credential route (`/customers/{id}/credentials`)
answers only that database's own API key and returns no password: it returns a
handle, the connection string sealed under `DB_ENCRYPTION_KEY`, which the
planner opens in process. On every chat turn the server gives the planner one
sealed API key per database the signed-in user connected
(`db_credential_handles`, built from that user's own connect sessions), plus
the database being analysed (`active_db_customer_id` /
`active_db_credential_handle`). So "transfer from my database to my other
database" resolves both ends, while naming a database another user connected
answers *not registered* and nothing is fetched. A collaborator on a shared
analysis gets the handles for their own databases, not the owner's. The handles
stay ciphertext in graph state and are never logged, traced or sent in
telemetry.

**Reads and writes are not symmetric, and this catches people out:**

| Direction | Files | Databases |
| --- | --- | --- |
| **Read** | CSV, JSON, Parquet | MySQL, PostgreSQL |
| **Write** | CSV, TSV, JSON, Parquet, Excel (`.xlsx`), XML, Avro, ORC | MySQL, PostgreSQL |

Avaloka writes eight file formats and reads three. CSV and Parquet stream
directly from a cloud bucket; **JSON must be loaded into Avaloka first** — if
your JSON sits in a bucket, convert it to CSV or Parquet before transferring.
To move data out of a format that is not readable, load it into a thread first,
then transfer from there.

All eight write formats are available when the destination is a cloud bucket.

### 8.3 HTTP API

`app/api/server.py` declares the main routes — threads and messaging, datasets
and upload, analysis and code, assets, models and inference, tasks and
scheduling, mission planning, swarm and trace, the catalog, connections and
integrations, and health. Counts in prose go
stale; `GET /docs` on a running server is authoritative. Full reference:
[api.md](api.md).

The essential loop:

```
POST /threads                            create a thread
POST /api/upload                         add data
POST /threads/{id}/messages              ask
GET  /api/assets/{session_id}            collect outputs
```

### 8.4 Command line and MCP

The **`avaloka` CLI** drives missions from a terminal without a browser:
`analyze`, `train`, `chat`, `batch`, `infer`, `deploy`, `coordinate` (the
swarm), `catalog` (list, show, use, forget), `benchmark` and `version`. The
generated [CLI User Guide](cli-user-guide.html) lists every option; a second
tool, `python -m app.interfaces.cli.main`, only plans and prices a workload
([cli.md](cli.md)).

The **MCP server** exposes Avaloka as a tool provider to MCP-compatible clients,
so an external agent or IDE can use Avaloka's data capabilities directly.

### 8.5 Deployment targets

| Target | Use |
| --- | --- |
| Local / kind | Laptop, CI |
| Google GKE | Production, with Ray/KubeRay |
| Amazon EKS | Production, with Ray/KubeRay |
| Azure AKS | Production, with Ray/KubeRay |

Set `CLOUD_PROVIDER` and that cloud's credential variables; nothing about a
particular account is compiled in. See [deployment.md](deployment.md).

### 8.6 Model providers

Avaloka is not tied to one LLM vendor. The switch is `INFERENCE_PROVIDER`
(`app/core/inference.py:68-102`):

| Value | Provider |
| --- | --- |
| `openrouter` | OpenRouter |
| `groq` | Groq Cloud |
| `openai` | OpenAI |
| `bedrock` | AWS Bedrock |
| `vertex` | GCP Vertex AI |
| `azure` | Azure AI / Azure OpenAI |
| `local` | In-cluster or local OpenAI-spec model — `vllm` and `ollama` are aliases for this |

**The default is OpenRouter running `openai/gpt-oss-120b`, matching the Helm
chart, and it is key-aware** (MP-01, owner decision 2026-11-01). With
`INFERENCE_PROVIDER` unset, `_default_provider_with_a_usable_key()` picks
OpenRouter if `OPENROUTER_API_KEY` is set, else Groq if a Groq key is, else
OpenAI if an OpenAI key is, else OpenRouter so the failure reports itself
(`app/core/inference.py`). OpenRouter requests are pinned to a provider
allowlist with `allow_fallbacks: false`, and GPT-6 Luna is the fallback tier
(`AVALOKA_OPENROUTER_*`, see [privacy-and-egress.md](privacy-and-egress.md)). An **explicit** setting is never second-guessed:
`INFERENCE_PROVIDER=openrouter` with no key disables the LLM and logs why. The
provider can also be set per agent — `INFERENCE_PROVIDER_PLANNING`,
`INFERENCE_PROVIDER_CODING`, `AVALOKA_<AGENT>_PROVIDER`.

The default model is `openai/gpt-oss-120b` (owner decision 2026-11-01), and the
Helm chart ships the same provider. OpenRouter requests are pinned to a
provider allowlist with `allow_fallbacks: false` and `sort: "throughput"`. The fallback
chain is GPT-6 Luna on OpenRouter, then gpt-oss-120b on Groq when a Groq key is
set; a reply answered by a fallback says which model answered and why
(`AVALOKA_OPENROUTER_*`, `AVALOKA_GROQ_FALLBACK_MODEL`, see
[privacy-and-egress.md](privacy-and-egress.md)).

`tool_choice` is resolved per provider rather than per client class, because
`local`, `openrouter` and `openai` all build the same `ChatOpenAI` object and the
two that matter need opposite values: OpenRouter rejects `required`, Ollama
needs it, and Vertex spells it `any`
(`tool_choice_for_provider`, `app/core/inference.py:177`). If you add a provider,
add it there too.

**Local models.** `INFERENCE_PROVIDER=local` (aliases `vllm`, `ollama`) points
at an OpenAI-compatible server on your own hardware, `INFERENCE_LOCAL_BASE_URL`.
In 2.0 the default local model is **IBM Granite 4.0 3B** (`granite4:3b`,
Apache-2.0, about 2 GB on disk and 5 GB resident at a 32k context, tool calling);
`gpt-oss:20b` is the quality option (13 GB on disk). The model is chosen by
`AVALOKA_<AGENT>_MODEL_LOCAL`, then `INFERENCE_LOCAL_MODEL_LARGE` / `_SMALL`,
then `INFERENCE_LOCAL_MODEL`. The Docker quickstart runs Ollama on the host with
`granite4:3b` too. **A model you run is never given a cloud backup**: when a
local provider fails the call fails and says so. Granite was measured on an
Apple-silicon Mac only, and because it over-routes English analysis requests that
name a column to training, the planner vetoes that route for them; that rule is
fitted to a test set and has not been re-checked on a running quickstart.

If a provider fails or deprecates a model, Avaloka falls back automatically —
including to a local model sized for the machine it is running on
(`AVALOKA_DEPLOYMENT_PROFILE`, `app/core/model_fallback.py:479`), so an outage
degrades service rather than stopping it.

### 8.7 Building blocks that are not screens yet

These ship in 2.0 as libraries or as the benchmark harness (the recipes and the report format are also used by Instant Analysis, §6.7, which is the only way the web app calls them). They are real code
with tests, but **nothing in the web app, the chat or the `avaloka` command
calls them yet**, so do not plan a workflow around a button.

| Piece | What it is | Reached by |
| --- | --- | --- |
| Analysis recipes (`avaloka.recipes`) | Ten tested analyses, also served by §6.7 — `profile`, `describe`, `trend`, `compare_periods`, `segment`, `correlate`, `regress`, `anomalies`, `cohort_retention`, `ab_test` — that compute every figure without a model, run on a bounded budget, and return pass / qualified / ask / refuse with plain-language reasons. A model may only parse the question into a closed vocabulary | `pip install 'avaloka[recipes]'` and `avaloka.recipes.run.load_and_run` |
| Outcome reports (`avaloka/outcomes`) | A report schema (version 1.1), a deterministic chart builder, HTML, Markdown and chat renderers, and a bounded what-if with live sliders. The HTML export is self-contained and inert offline | Python import |
| Skills (`avaloka/skills`) | 112 `SKILL.md` analysis skills (93 ready, 19 planned) with a loader and validator; nothing runs one | `docs/skills/CATALOG.md` |
| Data agent (`avaloka/data_agent`) | A bounded plan/act/inspect loop over read-only tools with analytical specialists, an answer review and eight data-quality checks. Used by the benchmark harness, which covers PostgreSQL, MongoDB, SQLite and DuckDB datasets | Benchmark and library |
| Connector contract (`avaloka/connectors`) | File, object-store, SQLAlchemy and PostgreSQL connectors with read limits (1,000,000 rows, 256 MiB), push-down guarded to one parameterised SELECT, and receipts that never carry query text | Used by cloud connections and the catalog |
| Instant Analysis | `POST /api/instant` runs one recipe over one upload and stores the run; `GET /api/instant/{run_id}` returns it, with `/export.html`, `/report.md` and `/notebook.ipynb`. The **Ask** page in the left rail and the report page at `/instant/{run_id}` use it | `/instant` page; API |

Benchmark results quoted in the release notes come from committed records and
were not re-run for this guide.

---

## 9. Prompting patterns

Avaloka responds to intent, not syntax. These patterns generalise across
capabilities.

**Be specific about the output you want.** "Average revenue by region, highest
first, with row counts" gets you exactly that. "Tell me about revenue" gets an
exploration.

**Ask for a plan when the work is expensive.** Adding "plan only — don't run it
yet" makes Avaloka propose before spending. Useful before training or a full
scan.

**Say when you need exactness.** Sampled answers are fast; "on the entire
dataset" makes them exact. Avaloka labels which it used either way.

**Refer to earlier work.** "The cleaned dataset from before", "the model we
trained" — thread memory resolves these.

**State preferences once.** "Always include row counts" applies to the rest of
the thread.

**Ask for the code.** "Show me the code you ran" returns it; exporting generated
code is open in every edition.

**Disagree with it.** If a result looks wrong, say so. Avaloka is built to hold
its position when the evidence supports it and to correct itself when it does
not — it will not simply agree with you.

### Questions worth asking that people forget

> "Is this model actually better than guessing?"
> "Was that computed on a sample or the whole dataset?"
> "What's the row count behind that percentage?"
> "Are there any data quality problems I should know about before I trust this?"

---

## 10. Editions

Two independent questions decide what you get:

| Question | Values | Decides |
| --- | --- | --- |
| **Where does it run?** | self-hosted · Avaloka-hosted | who pays for compute |
| **What did you buy?** | OSS · Free · Professional · Enterprise | which capabilities are licensed |

A capability is unavailable for one of four reasons:

| Reason | Meaning | Workaround |
| --- | --- | --- |
| `OPEN` | Not gated | — |
| `COST` | We provide the compute, so hosted plans are capped | **Self-host** |
| `COMMERCIAL` | Implementation is not in the OSS distribution | None |
| `PREVIEW LIMIT` | Open, with a stated size limit — used only for swarm clones | A higher edition |

**Open in every edition:** data analysis, generated-code export, local
execution, file connectors, **the swarm and its console, agent trace, the
personal dataset catalog, recovery, and every model provider**. The swarm's
limit is 2 clones on OSS and Free, 16 on Professional, unlimited on Enterprise.

**Cost-gated** (open when self-hosted): distributed Ray execution, entire-dataset
scans, scheduling, batch jobs, **ML training, ML inference**.

**Commercial:** database connectors, cloud connectors, cloud provisioning,
scheduled delivery, team collaboration, analysis sharing and comments,
notifications, the shared dataset catalog, org structure, SSO and audit.

These lists are `GATE_REASON` in `app/core/editions.py` — read it there if the
two ever disagree. ML training and inference sit in the cost list, not the
commercial one: the training code ships, and a self-hosted operator pays their
own compute bill.

`./scripts/install.sh --check` reports what your install resolves to (it execs
`scripts/check_edition.py`). Full matrix: [EDITIONS.md](EDITIONS.md).

Two caveats worth knowing before you plan around this list:

- **The matrix is a declaration, not a runtime permission check.** Outside
  tests, `resolve_capabilities()` is consulted at exactly one gating call site
  today — the public build's provider factory, for `cloud_provisioning`. The
  rest of the boundary is enforced by the commercial code not being in the
  distribution. See "How the boundary is enforced" in
  [EDITIONS.md](EDITIONS.md).
- **Database and cloud connectors are listed as Professional and Enterprise,
  but this release does not refuse them in code on a self-hosted install**; the
  matrix says what the editions promise, and the one boundary enforced at a call
  site besides the swarm cap is the public build's cloud-provisioning factory.
  Write plans around the matrix, but do not rely on the product to refuse.

---

## 11. Troubleshooting

| Symptom | Cause | Resolution |
| --- | --- | --- |
| A capability is refused | Edition gate | Run `install.sh --check`; if `COST` on a self-hosted install, that is a bug — please report it |
| A number differs between two answers | One was sampled, one was full | Ask "on the entire dataset" for the authoritative figure |
| Training is blocked | Integrity screen found leakage | Read the findings; a leaking feature usually should be dropped, not overridden |
| A model reports poor results | It did not beat the baseline | This is a real finding, not a failure — the signal may not be in the data |
| Startup fails naming a variable | Cloud identity is unconfigured | Set the named variable; Avaloka does not assume a project or registry |
| A provider returns 404 for a model | Model deprecated upstream | Fallback should engage automatically; verify with `scripts/ops/verify_models.py` |
| "LLM disabled" in the logs | No key for the selected provider | The default provider is OpenRouter, falling back to Groq or OpenAI if only those keys exist — set a key, or set `INFERENCE_PROVIDER` to one whose key you have (§8.6) |
| An upload is refused as too large | The file is over 100 MB (or the server's disk or memory) | Read it through a cloud connection (§3.7) |
| The swarm ran fewer clones than asked | The edition's clone cap (§6.4) | Expected; the reply says how many ran |
| A cloud connection answers `503` | No workspace database (Supabase) or no `DB_ENCRYPTION_KEY`, as in the Docker quickstart | Use a hosted or Helm install (§3.7) |
| A Ray job cannot reach SeaweedFS or MinIO | The endpoint is not reachable from the cluster | Set the Custom Endpoint URL to an address the cluster resolves (§3.7) |
| `401` on every API call | `SUPABASE_JWT_SECRET` unset or not matching your token | See [api.md](api.md); `GET /debug/whoami` returns `null` when the token does not verify |

---

## Appendix A — Capability to prompt map

| # | Capability | Example prompt |
| --- | --- | --- |
| 1 | Ingestion & catalog | "Register my Postgres database" |
| 2 | Discovery & profiling | "What's in this dataset? Schema with types and an example value per column." |
| 3 | Transformation | "Fill missing total_bedrooms with the column median and tell me how many rows you fixed." |
| 4 | Analytics & statistics | "Average median_house_value by ocean_proximity, highest first, with row counts." |
| 5 | Model planning | "Predict Survived using Pclass, Sex, Age, Fare. Show the plan first." |
| 6 | Training & registry | "Looks good — train it." |
| 7 | Inference & serving | "Deploy this model for predictions." |
| 8 | Data transfer | "Transfer aisles.csv from the instacart connection to the walmart connection." |
| 9 | Visualization | "Scatter of median_income vs median_house_value with a trend line." |
| 10 | Scheduling | "Every Monday 9am, recompute the fraud rate by ProductCD." |
| 11 | Fidelity & scale | "Now compute that on the entire dataset." |
| 12 | Memory & preferences | "Always include row counts in any table you show me." |
| 13 | Plan graph & summaries | "Show me the plan before you run it." |
| 14 | Swarm | "Swarm this: which segments drive churn?" |
| 15 | Agent trace | (button on an analysis; `GET /threads/{id}/trace`) |
| 16 | Dataset catalog | "List my datasets." · "Use my.sales_2024." |
| 17 | Recovery | (automatic; answer "median" or "leave them out" when asked) |

## Appendix B — Configuration reference

| Variable | Purpose |
| --- | --- |
| `CLOUD_PROVIDER` | `local` \| `gcp` \| `aws` \| `azure` |
| `CONTAINER_REGISTRY` | Override the derived image registry |
| `GCP_PROJECT_ID` · `GOOGLE_APPLICATION_CREDENTIALS` | GCP identity |
| `AWS_ACCOUNT_ID` · `AWS_REGION` | AWS identity |
| `AZURE_SUBSCRIPTION_ID` · `AZURE_LOCATION` · `AZURE_CONTAINER_REGISTRY` | Azure identity |
| `AVALOKA_DEPLOYMENT_PROFILE` | `laptop` \| `cluster` — sizes the local model tier |
| `AVALOKA_EDITION` · licence key | Edition selection |
| `DEFAULT_SAMPLE_MAX_ROWS` | Sampling ceiling for exploration (default `50000`, `app/agents/sampling_agent.py:18`) |
| `INFERENCE_PROVIDER` | LLM provider; default OpenRouter (key-aware), see §8.6 |
| `INFERENCE_LOCAL_BASE_URL` · `INFERENCE_LOCAL_MODEL` | Local model server and model (default `granite4:3b` for the `local` provider) |
| `EMBEDDING_PROVIDER` · `EMBEDDING_OPENAI_API_KEY` | Memory embeddings; default `local` |
| `MEMORY_L4_BACKEND` | Layer 4 episodic memory: `none` (default) or `pgvector` (chart: `memory.l4Backend`) |
| `AVALOKA_RAY_IMAGE` | Image Ray jobs run on (chart: `ray.image`) |
| `AVALOKA_EXECUTOR_URL` | Code executor address; set by the quickstart and the chart |
| `AVALOKA_SWARM_ALLOW_PATHS` | Allow server-path swarm sources (off by default) |
| `AVALOKA_REPLAN_MAX_ATTEMPTS` · `AVALOKA_REPLAN_MEASURED_CHOICE` | Recovery attempts; the pre-set answer for non-interactive runs (§6.6) |
| `AVALOKA_SELF_HOSTED_MAX_UPLOAD_BYTES` | Override of the machine-derived upload bound on a self-hosted install |
| `AVALOKA_AUTH_MODE` | `local` for the single-user password mode |
| `LANGGRAPH_API_URL` | Empty by default: no LangGraph server runs unless you set it |
| `SUPABASE_JWT_SECRET` · `SUPABASE_URL` | API authentication — see [api.md](api.md) |
| `AVALOKA_MAX_UPLOAD_FILE_BYTES` · `AVALOKA_MAX_UPLOAD_FILES` · `AVALOKA_MAX_UPLOAD_TOTAL_BYTES` | Upload ceilings (100 MB per file on every deployment; 10 files and 200 MB per request on hosted plans) |
| `INFERENCE_IDLE_TIMEOUT_S` | Idle seconds before a served model scales to zero (default `7200`) |

Provider and model variables are documented in `.env.example`.

---

*Avaloka is open source under the Apache License 2.0. Corrections and additions
to this guide are welcome — see [CONTRIBUTING.md](../CONTRIBUTING.md).*
