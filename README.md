<p align="center">
  <img src="docs/images/avaloka-logo.png" width="360" alt="Avaloka">
</p>

# Avaloka

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](docs/versions.md)
[![Ray](https://img.shields.io/badge/runs%20on-Ray%20%2F%20KubeRay-028CF0.svg)](https://www.ray.io/)
[![GitHub Stars](https://img.shields.io/github/stars/guruvaidev/avaloka?logo=github&style=flat-square&color=0066cc)](https://github.com/guruvaidev/avaloka)

**Ask a question about your data. A team of AI agents plans the analysis,
writes and checks the Python, runs it, and returns the answer together with the
code that produced it and the evidence behind it.**

Avaloka 2.0 is open source (Apache 2.0). Run it from the command line on your
laptop, or as a web app on your own machine or Kubernetes cluster. Choose any
model, including one that runs on your own hardware.

[Quickstart](#quickstart) · [What's new in 2.0](#whats-new-in-20) ·
[Architecture](#architecture) · [Skills](#skills) · [Models](#bring-your-own-model) ·
[Upgrading from 1.0.x](#upgrading-from-10x) · [Docs](docs/DOCS_MAP.md) ·
[Blog](https://avaloka.ai/blog)

## What's new in 2.0

Avaloka 2.0 turns one analysis pipeline into a team of agents you can watch,
check and extend. Everything below works in a running install unless it is
listed under "Building toward".

### Get an answer in minutes

- **Ask one question, get a checked report.** On the web app's Ask page, drop in
  a CSV or Excel file (or pick a sample) and ask. Ten tested analysis recipes
  compute the figures: profile, describe, trend, compare periods, segment,
  correlate, regress, anomalies, cohort retention and A/B test. A model never
  writes a number. You get a report, a report with named caveats, one question
  back, or a plain-words refusal that says why. Reports download as HTML or
  Markdown, with a notebook that reproduces them.
- **Big files stay honest.** Avaloka sizes a job before it starts. A file too big
  for a live full read gets a clearly marked sampled analysis now, with the
  full pass offered as a batch job (`avaloka batch`).
- **Bring the files you already have.** CSV, TSV, Excel, JSON, JSON Lines,
  Parquet, ORC, Avro and XML load without conversion. Large files are read from
  your own cloud or S3-compatible storage.

### Find, reuse and trust your data

- **A catalog of your datasets.** Every upload, connected table and analysis
  output is remembered by name and version, with schema history and lineage. Say
  "use `my.sales_2024`" in chat, or run `avaloka catalog list|show|use|forget`.
  Delete a dataset and Avaloka removes what hangs off it.
- **Answers you can audit.** Each chat turn has an agent trace, as a page in the
  web app and at `GET /threads/{id}/trace`. It shows what each agent decided, ran
  and spent, and draws the plan from the data operations it contains.
- **Recovery from a failed run.** When a run on the full data fails, Avaloka
  diagnoses the error, repairs the data or the code, runs again, and tells you
  each repair.

### Do more with a team of agents

- **A swarm you can watch.** `avaloka coordinate` splits a dataset between
  copies of Avaloka and merges one answer. It runs in every edition (two copies
  in open source), with a live Swarm page in the web app.
- **Safer by design.** Code a model writes runs in a separate executor with no
  secrets and no route to your databases or the internet
  ([what it covers](docs/releases/2.0.md#generated-code-isolation-what-it-covers)).

### Keep it private and yours

- **Run it on your hardware.** The default local model is Granite 4.0 3B
  (2.1 GB on disk), which keeps the quickstart light. It is not tuned for heavy
  work: for demanding questions use a larger local model (`gpt-oss:20b`) or a
  hosted one. With a local model, no model request leaves your environment.
- **Memory you control.** Memory stays with the conversation it came from,
  embeddings are computed locally unless you opt in to OpenAI, and long-term
  memory can live in PostgreSQL with pgvector.

### Building toward

These are written and tested, but have no screen, chat or command of their own
yet:

- the recipe library beyond what Instant Analysis picks;
- what-if scenarios (Python, `avaloka.outcomes`);
- a library of 112 analysis [skills](#skills);
- a data agent for PostgreSQL, MongoDB, SQLite and DuckDB, run today through the
  benchmark (the app's chat does not use it yet).

[Release notes](docs/releases/2.0.md) · [CHANGELOG](CHANGELOG.md)

## Quickstart

### Command line: no API key, no cloud account

You need Git, Python 3.11 or 3.12, and a [supported platform](#platform-support).

```bash
git clone https://github.com/guruvaidev/avaloka.git && cd avaloka
./scripts/install.sh && source .venv/bin/activate     # ends with "Install complete."
```

```bash
avaloka analyze app/sample_data/healthcare_dataset.csv \
        --goal "average billing amount by medical condition"
```

The first install takes a few minutes. The answer prints in the terminal, and a
folder under `avaloka-analysis/` keeps the report, the code that reproduces the
run (`analysis.py`, `analysis.ipynb`) and where each number came from.

Also try `avaloka train`, `avaloka chat` and `avaloka coordinate` (the swarm),
on your own CSV, Parquet, Excel, JSON, XML, ORC or Avro files. They compute on
your machine without a model. See the [CLI guide](docs/cli-user-guide.html).

### Web app: one machine, with Docker

You need Docker with Compose v2, about 12 GB of free disk, and
[Ollama](https://ollama.com) on the same machine. `scripts/quickstart.sh` pulls
no model: it checks that Ollama answers, and asks for `granite4:3b` (2.1 GB,
about 5 GB of memory at the 32k context it is served with; Apache-2.0,
tool-capable), the product's default local model, chosen for a light
quickstart. Heavier work needs a larger local model (`gpt-oss:20b`, 13 GB) or a
hosted one. Set `INFERENCE_LOCAL_MODEL` in `.env.quickstart` to change it.

> **Try your demo questions first.** `granite4:3b` can send an analysis question
> to the training route. Avaloka overrides this for common English requests that
> name a column, but other phrasings can still be misrouted. Before that override
> existed, about 30% of short statistics questions such as `what is the mean of
> age` went to training. The questions these docs suggest have not been run on
> `granite4:3b` since.

```bash
ollama pull granite4:3b           # the quickstart's model (2.1 GB)
scripts/quickstart.sh up          # builds, starts, and prints the address
scripts/quickstart.sh password    # sign in as local@avaloka.local
scripts/quickstart.sh down        # stop; your data is kept
```

This is a single-user setup for one machine. For a hosted model or no internet
egress, see the [Install Guide](docs/INSTALL.md#quickstart-the-web-app-on-one-machine).

### Kubernetes

A Helm chart (`deploy/helm/avaloka`) deploys the platform. Read the
[security notice](#security-notice), then follow the
[Install Guide](docs/INSTALL.md) and [Deployment](docs/deployment.md). If
something does not work, run `python scripts/doctor.py` first.

## Architecture

<p align="center">
  <img src="docs/images/avaloka-architecture.png" width="640" alt="Avaloka's architecture in six bands: your data (sources and the dataset catalog), grounding (question, memory, profiling, planner), a code loop (coder, static checks, sample run, review), evidence gates (full run, leakage check, claim verifier, answer and report), one place that routes every agent to a model, and the surfaces around the pipeline (Instant Analysis, swarm, agent trace, skills library).">
</p>

The figure shows the core analysis pipeline and the parts around it. The
command line has its own specialists and needs no server. Roles and request
lifecycle: [Architecture](docs/architecture.md).

## Skills

*A library of 112 skills today (93 `ready`); the agent does not select them
yet.* A **skill** is a vetted analysis method written as a plain file, so it
can be read, reviewed and tested like code. Each lives at
`avaloka/skills/<domain>/<name>/SKILL.md`: front matter a program reads (the
columns it needs, its steps, the statistical guards it must pass, a seeded
dataset with a planted answer) and five sections a person reads (*Use when*,
*Clarify first*, *Method*, *Statistical guards*, *Report*). The guards are the
point: a skill states what must be true before its answer is reported. Every
`ready` skill is tested against generated data where the right answer is known.

| Skill | What it does for you |
| --- | --- |
| `two-sample-comparison` | Tells you whether two groups differ, with an effect size and an interval, never a bare p-value |
| `difference-in-differences` | Estimates what a policy or launch caused, and tests the parallel-trends assumption instead of assuming it |
| `ab-test-design` | Sizes an experiment: visitors per arm and the weeks it needs |
| `fanout-join-audit` | Checks a join before any figure is computed over it: how many rows it multiplies |
| `pii-detection` | Finds the columns that identify a person and masks them before analysis reads a row |

**How a skill is chosen.** The contract is built for the planner to match a
question to a skill's front matter, cues first and a model second. In this
release that wiring is not in place: skills load, validate and pass their
tests, and the planner does not select them yet.

**Add your own.** Copy a skill folder, edit its `SKILL.md` (the loader names any
value outside its fixed vocabularies), run `python -m avaloka.skills.catalog
--write` and `pytest tests/skills`. The contract is `avaloka/skills/schema.py`;
the list is the [skill catalogue](docs/skills/CATALOG.md).

## Measured, not claimed

On [DataAgentBench](https://arxiv.org/abs/2603.20576), 54 questions that span
PostgreSQL, MongoDB, SQLite and DuckDB, Avaloka's data agent solved **14 of 54**
with `gpt-oss-120b`, our default hosted model, and 28 of 54 with Haiku 5.5, one
try each. This measures the data agent component (`avaloka/data_agent`), which
is not yet what the app's chat uses. We used our own harness and the benchmark's
checkers, not its five-try protocol, so it is not a leaderboard result. Run records and
how each result was produced are in the [pinned run report](docs/benchmarks/2.0.0-pinned-run.md).

**Note on these DataAgentBench figures:** part of the data agent's answer checking and
prompting was written from failures on specific benchmark questions. The figures were measured
before those parts were replaced with general rules, and the effect on them was not measured.
They are kept as published.

<!-- eff2d8db:start -->
**Later code (`eff2d8db`, one run each):** 34 of 54 with Sonnet 5.5, 33 of 54 with GPT-5.6 Terra, 22
of 54 with `gpt-oss-120b`, 2 of 54 with `granite4:3b`. The agent's benchmark-shaped rules were
replaced before these runs, and the runner changed too, so they are not a before-and-after of one
change. Details, including timeouts caused by our own runner, are in [section 9 of the report](docs/benchmarks/2.0.0-pinned-run.md).
<!-- eff2d8db:end -->

## Bring your own model

The default is `openai/gpt-oss-120b` through OpenRouter (`OPENROUTER_API_KEY`).
Set `INFERENCE_PROVIDER` to `openai`, `groq`, `azure`, `bedrock`, `vertex` or
`local` (vLLM or Ollama on your hardware); planning, coding and visualization
can each use a different one. Prompts carry table schemas and sample rows:
[where prompts go](docs/privacy-and-egress.md). To keep them in your
environment use `local`, set `AVALOKA_DISABLE_MODEL_FALLBACK=1` and leave hosted
keys unset. Keys and install steps: [Install Guide](docs/INSTALL.md).

## How to read an answer

A model writes Avaloka's words; the figures come from code that ran on your
data. Leaked targets are refused before training, a trained model must beat a
trivial baseline, and a claim verifier (no language model) holds back any figure
the code did not compute. These checks reduce mistakes, not rule them out: review
results and code before you rely on them.
[What has been tested, and where it is thin](docs/test-reports/three-pillar-coverage.md)

**Known limits**

- A workbook with several sheets uploads its longest sheet; upload the one you mean on its own.
- The swarm runs its copies as threads on one machine in every edition.
- Local models can mistake an analysis question for a training request. The rule
  that overrides this was fitted to hand-written English prompts, so expect
  misses in other languages. `INFERENCE_ROUTER_MODEL` can name a separate local
  model for that call.

## Platform support

Native install: macOS 14+ on Apple Silicon, Intel Macs through conda
([steps](docs/INSTALL.md#intel-macs); not run on Intel hardware), and Linux
x86_64 (glibc 2.28+). Linux arm64 is untested; Windows needs WSL2. Python 3.11
or 3.12 only. Details: [requirements](docs/INSTALL.md#requirements).

## Editions

Open source (this repository) and a free tier on Avaloka cloud include analysis,
code generation and export, the swarm (2 copies per mission) and the trace.
Open source also runs Ray, scheduled and batch jobs, model training and
inference serving. Professional (16 copies) and Enterprise (unlimited) run in
your cloud, add the cloud and database connectors, provisioning onto a cloud
cluster, and teams with sharing and comments. How each boundary works:
[docs/EDITIONS.md](docs/EDITIONS.md).

| Open source | |
| --- | --- |
| **Tested on** | macOS and Linux laptops; a single-node `kind` cluster; small self-managed clusters |
| **Not tested on** | large multi-node clusters, autoscaling node pools, multi-tenant or production workloads |
| **Support** | community, best-effort. You run it at your own risk. |

For hosted or larger deployments see [avaloka.ai](https://avaloka.ai) or email
**[support@avaloka.ai](mailto:support@avaloka.ai)**.

## Upgrading from 1.0.x

- **Learned memory starts empty.** Memory is scoped to the conversation it came
  from; 1.0 rows are never read again (and not deleted). General preferences
  follow you.
- **Memory embeddings are local.** OpenAI is used only with `EMBEDDING_PROVIDER=openai`
  **and** `EMBEDDING_OPENAI_API_KEY`; in 1.0 any `OPENAI_API_KEY` could send
  memory text there.
- **On Kubernetes, MLflow and Ray need credentials** (generated into the release
  Secret; KubeRay operator 1.6.2). See
  [Ray and MLflow authentication](docs/deployment.md#ray-and-mlflow-authentication).
- **The chart's code executor is on.** Set `executor.enabled=false` only to debug.
- **No LangGraph server by default.** `LANGGRAPH_API_URL` now defaults to empty;
  set `langgraph.enabled=true` (or `langgraph.externalUrl`) to keep one.
- **Long-term memory is pluggable.** `MEMORY_L4_BACKEND` defaults to `none`;
  `pgvector` uses PostgreSQL ([guide](docs/upgrade-l4-pgvector.md)). Milvus is removed.

## Learn more

[Install Guide](docs/INSTALL.md) · [User Guide](docs/USER_GUIDE.md)
([PDF](docs/Avaloka-AI-2.0-User-Guide.pdf)) ·
[Technical User Guide](docs/TECHNICAL_USER_GUIDE.md)
([PDF](docs/Avaloka-AI-2.0-Technical-User-Guide.pdf)) ·
[CLI Guide](docs/cli-user-guide.html) · [Developer Guide](docs/guide/index.html) ·
[Architecture](docs/architecture.md) · [Deployment](docs/deployment.md) ·
[Benchmarks](docs/benchmarks/2.0-vs-1.0.md) · [Research](docs/research/)

## Built on, contributing, license

Ray and KubeRay, Arrow, Daft, PostgreSQL, Redis, Chroma, SeaweedFS, PyTorch,
scikit-learn, ONNX, MLflow, LangGraph, FastAPI, Celery, Supabase, Kubernetes and
Helm ([NOTICE](NOTICE); [thanks to those communities and others](docs/ACKNOWLEDGEMENTS.md),
including [Groq](https://groq.com/) and
[Martin Kleppmann](https://github.com/ept)'s
[Designing Data-Intensive Applications](https://dataintensive.net/)).
Contributions are welcome under the [Developer Certificate of Origin](https://developercertificate.org/)
(`git commit -s`, no CLA): see [CONTRIBUTING.md](CONTRIBUTING.md). Apache License 2.0,
see [LICENSE](LICENSE).

## Security notice

> [!WARNING]
> **ChromaDB has unfixed vulnerabilities.** Avaloka uses ChromaDB. Its latest
> release, 1.5.9, has two critical and two high advisories with no fixed
> version. The Helm chart runs a ChromaDB server by default, pinned to 1.5.9,
> with no authentication. A NetworkPolicy admits only the API and LangGraph
> pods, which limits who can reach it but fixes none of the advisories, and
> works only where your cluster network enforces NetworkPolicy.
> **Read [what is affected and how to reduce the risk](SECURITY.md#chromadb-no-fixed-release)
> before deploying.** If you do not need a shared store, install with
> `--set chroma.enabled=false`.

Before you deploy:

- **Generated code is untrusted.** It runs in an isolated executor in the web
  quickstart and the Helm chart. In a local-process or command-line run it runs
  on your machine as you. The chart's isolation relies on a network plugin that
  enforces NetworkPolicy.
- **Keep the API, Ray and MLflow off untrusted networks**, and set
  `MCP_SERVICE_TOKEN` to the same value on the API and the MCP server
  ([SECURITY.md](SECURITY.md)).
- **Two dependencies are source-available, not open source:** `langgraph-api`
  and `langgraph-runtime-inmem` (Elastic-2.0) forbid offering them as a hosted
  service ([THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md)).
- **Mirror the object-store image.** The chart's SeaweedFS image is pulled from
  one Docker Hub repository (pinned by digest); copy it to a registry you control.

Found a security issue? Report it privately, as [SECURITY.md](SECURITY.md)
describes.
