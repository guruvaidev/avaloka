<p align="center">
  <!-- Placeholder for the owner to replace: keep the file name docs/images/avaloka-logo.svg. -->
  <img src="docs/images/avaloka-logo.svg" width="360" alt="Placeholder for the Avaloka logo">
</p>

# Avaloka

[![License](https://img.shields.io/badge/license-Apache%202.0-blue.svg)](LICENSE)
[![Python](https://img.shields.io/badge/python-3.11%20%7C%203.12-blue.svg)](docs/versions.md)
[![Ray](https://img.shields.io/badge/runs%20on-Ray%20%2F%20KubeRay-028CF0.svg)](https://www.ray.io/)
[![GitHub Stars](https://img.shields.io/github/stars/guruvaidev/avaloka?logo=github&style=flat-square&color=0066cc)](https://github.com/guruvaidev/avaloka)

**Ask a question about your data in plain language. A team of AI agents plans the
analysis, writes the Python, checks it, runs it, and shows its work.**

Avaloka is for people who have data and a question, not a free week to clean,
join and chart it. It runs on your laptop, or on your own Kubernetes cluster,
and it checks its own answers before it shows them.

[Quickstart](#quickstart) · [How it works](#how-it-works) · [What's new](#whats-new-in-101) ·
[Install Guide](docs/INSTALL.md) · [Docs](docs/DOCS_MAP.md) · [Blog](https://avaloka.ai/blog)

## What you get

- **An answer, and the code behind it.** Every run leaves a report, the Python
  that produced it, and a record of where each number came from.
- **Answers that are checked.** Generated code is validated before it runs, a
  trained model must beat a trivial baseline, and the numbers in a summary are
  compared with what was computed.
- **Models from question to production.** Train, track in MLflow, and serve a
  model, on your laptop or on a Ray cluster.
- **Your data stays with you.** There is no Avaloka service. Use a local model
  and local embeddings and no prompt leaves your machine
  ([what can still leave](docs/privacy-and-egress.md#local-models-what-can-still-leave)).
- **Your choice of model.** Claude, GPT, Gemini or a model on your own hardware.
- **Real-world files.** CSV, TSV, Parquet, Excel, JSON, XML, ORC and Avro, and
  connections to PostgreSQL, MySQL, SQL Server, Oracle, MongoDB, S3, GCS and
  Azure Blob.

## Quickstart

**Two commands. No API key, no cloud account.** You need Python 3.11 or 3.12 on
Linux or macOS (an Intel Mac needs [one conda step first](docs/INSTALL.md#intel-macs)).

```bash
git clone https://github.com/guruvaidev/avaloka.git && cd avaloka
./scripts/install.sh && source .venv/bin/activate     # ~5–10 minutes; prints "Everything checks out"
```

Then ask about one of the sample datasets that ship with the repo:

```bash
avaloka analyze app/sample_data/healthcare_dataset.csv \
        --goal "average billing amount by medical condition"
```

The answer prints in the terminal, and a folder under `avaloka-analysis/` keeps
everything behind it:

| File | What it is |
| --- | --- |
| `executive_report.html` | the decision summary: open it in a browser |
| `README.md` | findings, assumptions and limitations |
| `analysis.py` · `analysis.ipynb` | code that reproduces the run exactly |
| `goal_analysis.json` | the full answer as data |
| `lineage.json` · `data_quality.json` | where every number came from |

More to try:

```bash
avaloka train app/sample_data/yellow_tripdata_2015-01_dataset_50k.csv --target payment_type   # ~2 min
avaloka chat  app/sample_data/healthcare_dataset.csv     # ask follow-up questions
avaloka coordinate app/sample_data/healthcare_dataset.csv --workers 2 \
        --goal "average billing amount by medical condition"   # two copies of Avaloka, one answer
```

Your own files work the same way: CSV, TSV, Parquet, Excel, JSON, XML, ORC and
Avro. All of this runs on your machine with no model and no key; add a model
only when you want conversation and richer wording
([Bring your own model](#bring-your-own-model)).

Want the web app, the API, Ray or Kubernetes? See the [Install Guide](docs/INSTALL.md).
If something does not work, run `python scripts/doctor.py` first. The full CLI
reference is [README_CLI.md](README_CLI.md).

---

## How it works

You ask in plain language. A small team of agents does the work, and each one
has a single job:

- **Planner** talks to you and decides the next step.
- **Sampling and profiling** read the data and find the columns that matter.
- **Coder** writes the Python. **Validator** checks it three ways before it runs.
- **Execution** runs it on your laptop, as a Kubernetes job, or on a Ray cluster.
- **Training** fits and tracks models. **Visualization** draws the charts.

Three more agents only check the others:

- **Integrity** refuses to train on leaked targets or duplicated splits.
- **Evaluation** makes every model beat a trivial baseline.
- **Claim verifier** compares the written summary with the computed numbers. It
  uses no language model, so the check cannot invent anything itself.

<p align="center">
  <img src="docs/images/avaloka-architecture-1.0.svg" width="640" alt="How Avaloka works: a question goes to planning, then the coder and validator, then execution and training, and three checks stand between the result and you.">
</p>

The full roster and the request lifecycle are in [Architecture](docs/architecture.md).

---

## What's new in 1.0.1

A security and bug-fix release of 1.0.0, with a few changed defaults and new
limits. The full list is in the [CHANGELOG](CHANGELOG.md).

- **Your data stays where you put it.** A local model no longer gets a cloud
  backup, the usage reporting we found in libraries we install is
  [switched off](docs/privacy-and-egress.md#third-party-usage-beacons), and
  copying `.env.example` no longer turns LangSmith tracing on.
- **Safer to expose.** Fixes in the model server, inference service, MCP server
  and web UI close ways to read files, reach internal addresses or see secrets
  in logs. LangChain and LangGraph move to 1.x, and other dependencies move past
  advisories that have a fix.
- **Fewer surprises.** Compressed or binary content named `.csv` or `.tsv` is
  refused with a message that says what the file holds, and training on a shared
  KubeRay cluster now runs.
- **Bounded cluster costs.** Per-job and per-user Ray clusters are capped. The
  cleanup of old per-job clusters only logs until you turn it on.
- **Milvus is removed.** Neither Milvus nor `pymilvus` ships any more. Layer 4
  episodic memory is off by default; you can opt in to keeping it in
  [PostgreSQL with pgvector](docs/upgrade-l4-pgvector.md).
- **Intel Macs** install [through conda](docs/INSTALL.md#intel-macs).

**Before you upgrade from 1.0.0:**

- **If you ran Milvus, its data is no longer read** and nothing migrates it
  automatically. The root `docker-compose.yml`, which started Milvus and its
  companions, is gone too. See
  [moving your rows to pgvector](docs/upgrade-l4-pgvector.md#moving-layer-4-rows-out-of-a-milvus-deployment).
- The default local model is now `granite4:3b`. Pull it, or set the model you want.
- If you have a `.env`, empty the `LANGSMITH_API_KEY` line unless you want traces.
- On Kubernetes, upgrade the web UI image with the chart and reload open tabs.
  The [CHANGELOG](CHANGELOG.md) covers ChromaDB access, resource requests and
  `--reuse-values`.

## What's in 1.0

1.0 is about **reading real-world data correctly, and being honest when it
can't.**

- **Spreadsheets as people make them.** Avaloka finds the real header under
  title rows, joins two-row headers, and does not count subtotal rows as data.
  It tells you what it assumed.
- **More formats.** JSON, XML, ORC and Avro join CSV, TSV, Parquet and Excel. A
  file with no single sensible reading is refused with a clear message.
- **No confident wrong answers.** If your question names a measure Avaloka
  cannot find, it says so and lists the candidate columns.
- **Stricter self-checks.** A model that does not beat its baseline is never
  announced as a success, and a wrong "lowest" or "highest" in a summary is
  caught against the numbers.
- **A benchmark that can fail.** New tasks grade whether the data was
  *understood*, not just whether the pipeline ran.
- **In the product:** a Ray jobs panel, Auto Insights across sheets, notifications
  and clearer charts.
- **Authenticated database connections.** **Self-hosters must set
  `MCP_SERVICE_TOKEN`** (the same value on the API and the MCP server). See
  [SECURITY.md](SECURITY.md).

## What's next in 2.0

Planned for the next open-source release. None of it is in 1.0.1, and details
may change. Follow the [blog](https://avaloka.ai/blog) for news.

- **Watch the swarm work.** A live page for `avaloka coordinate`, where copies
  of Avaloka split a dataset and merge one answer (two copies in open source).
- **See what happened.** A trace of every chat turn, and a planner graph drawn
  from the operations that actually ran.
- **A second attempt after a failed run.** Avaloka diagnoses the error, repairs
  the data or the code, runs again, and tells you each repair.
- **Find your data again.** A personal dataset catalog with versions and lineage.
- **Safer by default.** Generated code runs in an isolated executor on
  Kubernetes, MLflow and Ray require authentication, and memory stays with the
  conversation it came from.
- **Deeper statistics when the question needs them,** and cross-validation with
  confusion matrices when you train.

---

## Bring your own model

Avaloka is not tied to one vendor. The quickstart needs no model at all.

| To use | Set | It needs |
| --- | --- | --- |
| **OpenRouter** (the default: `openai/gpt-oss-120b`; Claude and others) | `INFERENCE_PROVIDER=openrouter` | `OPENROUTER_API_KEY` |
| OpenAI GPT, or an OpenAI-compatible API | `openai` | `OPENAI_API_KEY` |
| Claude on AWS Bedrock | `bedrock` | AWS region and credentials |
| Gemini on Google Vertex AI | `vertex` | Google Cloud credentials |
| Azure OpenAI | `azure` | endpoint, key and a deployment name |
| Groq | `groq` | `GROQ_API_KEY` |
| **A model on your own hardware** (Ollama, vLLM) | `local` | `INFERENCE_LOCAL_BASE_URL` |

Planning, coding and visualization can each use a different provider
(`INFERENCE_PROVIDER_PLANNING`, `_CODING`, `_VIZ`). The default local model is
`granite4:3b` (2.1 GB); `gpt-oss:20b` is the quality option. With `local`,
prompts stay with your model. Memory embeddings are local by default.
[Where prompts go](docs/privacy-and-egress.md) lists every destination.

The CLI's `--llm` option uses Claude (`ANTHROPIC_API_KEY`) in this release.

---

## Run it your way

| | |
| --- | --- |
| **On your laptop** | The [Quickstart](#quickstart). |
| **On your own cluster, offline** | [Running completely offline](docs/INSTALL.md#running-avaloka-completely-offline): a local model server, the embedding model in the image, and storage, memory and auth from the Helm chart. |
| **In your cloud, provisioned for you** | The Professional and Enterprise editions ([avaloka.ai](https://avaloka.ai)). |

| Editions | **Open Source** | **Free** | **Professional** | **Enterprise** |
| --- | --- | --- | --- | --- |
| Analysis, code generation, visualization, code export | ● | ● | ● | ● |
| Ray, scheduler, batch jobs | ● | ○ | ● | ● |
| Model training, registry, inference serving | ● | ○ | ● | ● |
| Cloud and database connectors | ○ | ○ | ● | ● |
| Provisioning onto a cloud cluster | ○ | ○ | ● | ● |
| Teams, sharing, comments, notifications | ○ | ○ | ● | ● |

Open source is the same engine on your own hardware, not a trial. It is sized
for a laptop or a small self-managed cluster.

| Open source | |
| --- | --- |
| **Tested on** | macOS and Linux laptops; a single-node `kind` cluster; small self-managed clusters |
| **Not tested on** | large multi-node clusters, autoscaling node pools, multi-tenant or production workloads |
| **Support** | community, best-effort. You run it at your own risk. |

For scale, SLAs or a hosted service see [avaloka.ai](https://avaloka.ai) or email
**[support@avaloka.ai](mailto:support@avaloka.ai)**. How each boundary is
enforced: [docs/EDITIONS.md](docs/EDITIONS.md).

---

## What is proven, and where it is thin

We would rather publish the gaps than overclaim.

- **Tested:** the hermetic gate (`./scripts/ci.sh --fast`) runs with no network
  and no services, on Python 3.11 and 3.12.
- **Graded:** a deterministic benchmark with no language model passes 39 of 50
  tasks. The 11 that fail are declared
  [known defects](avaloka/benchmark/known_defects.py), and any new failure fails
  CI. The number is a floor, not a leaderboard; what it does not measure is in
  [docs/benchmarks.md](docs/benchmarks.md).
- **Thin:** lineage is covered by 2 test cases, and memory carries context
  forward without a claim that it makes analyses measurably better.
  [Coverage report](docs/test-reports/three-pillar-coverage.md).

**Known limits**

- In a multi-sheet workbook the upload path reads the longest sheet, not
  necessarily the one you ask about. Upload that sheet on its own. The CLI reads
  fewer spreadsheet layouts than the upload path.
- Two installed packages are source-available, not open source:
  `langgraph-api` and `langgraph-runtime-inmem` are under Elastic-2.0, which
  forbids offering them as a hosted service. Read the terms before you
  redistribute an image or run Avaloka as a service. The PostgreSQL drivers
  (`psycopg`, `psycopg2-binary`) are LGPL, used unmodified. See
  [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).
- A plain `pip install -r requirements.txt` on Linux downloads several
  gigabytes of NVIDIA CUDA libraries, even with no GPU. `./scripts/install.sh`
  installs CPU builds when it sees no GPU; by hand, see
  [Linux without a GPU](docs/INSTALL.md#linux-without-a-gpu).
- ChromaDB has unfixed advisories: see the [security notice](#security-notice).
- The chart's default object store, SeaweedFS, is pulled from one Docker Hub
  repository and pinned by digest. Mirror it into a registry you control.

---

## Learn more

| | |
| --- | --- |
| [Install Guide](docs/INSTALL.md) | Laptop, Kubernetes, offline and air-gapped |
| [User Guide](docs/USER_GUIDE.md) | Sign in, upload, ask, connect a database, train |
| [CLI Guide](README_CLI.md) | Every `avaloka` command |
| [Developer Guide and SDK](docs/guide/index.html) | Build on Avaloka from Python |
| [Architecture](docs/architecture.md) | The agent team and the request lifecycle |
| [Deployment](docs/deployment.md) | Helm, Ray and KubeRay, storage |
| [Benchmarks](docs/benchmarks.md) | What was measured, and what it does not cover |
| [Model routing and cost](docs/model-routing-cost.md) | What each agent costs per turn |
| [Research](docs/research/) | The paper behind the system |

Every document, and who it is for: [docs/DOCS_MAP.md](docs/DOCS_MAP.md).

## Built on

Ray and KubeRay, Arrow, Daft, PostgreSQL, Redis, Chroma, SeaweedFS, PyTorch,
scikit-learn, ONNX, MLflow, LangGraph, FastAPI, Celery, Supabase, Kubernetes
and Helm. Attribution and licences are in [NOTICE](NOTICE). Our thanks to those
communities, and to [Groq](https://groq.com/) for the inference speed that makes
the planner feel like a conversation.

## Contributing

We would love your help. Setup, conventions and the pull request workflow are in
[CONTRIBUTING.md](CONTRIBUTING.md). Contributions are accepted under the
[Developer Certificate of Origin](https://developercertificate.org/): sign your
commits with `git commit -s`. No CLA.

## Security notice

> [!WARNING]
> **Security notice: ChromaDB has unfixed critical vulnerabilities.** Avaloka
> uses ChromaDB 1.5.9, the latest release, and no fixed version exists: two
> critical and two high advisories, on every platform. The Helm chart runs a
> ChromaDB server by default, with no authentication. A NetworkPolicy limits it
> to the API and LangGraph pods, but only where the cluster's network plugin
> enforces NetworkPolicy, and it does not remove the vulnerabilities.
> **Read [what is affected and how to reduce the risk](SECURITY.md#chromadb-no-fixed-release)
> before deploying.**

Found a security issue? Report it privately, as [SECURITY.md](SECURITY.md) describes.

## License

Apache License 2.0, see [LICENSE](LICENSE). Third-party attribution is in
[NOTICE](NOTICE).
