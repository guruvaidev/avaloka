# Contributing to Avaloka

Thanks for your interest in improving Avaloka — an agentic team of data
scientists that takes any dataset from raw data to model inference. This guide
explains how to set up your environment, the conventions we follow, and how to
get a change merged.

By participating you agree to abide by our [Code of Conduct](CODE_OF_CONDUCT.md).

## Table of contents

- [Ways to contribute](#ways-to-contribute)
- [Development setup](#development-setup)
- [Project layout](#project-layout)
- [Coding conventions](#coding-conventions)
- [Testing](#testing)
- [Commit and PR conventions](#commit-and-pr-conventions)
- [Licensing of contributions](#licensing-of-contributions)
- [Sign your work](#sign-your-work)
- [Project Structure](#project-structure)

## Ways to contribute

- **Report bugs** and request features via the issue tracker.
- **Improve documentation** — the `docs/` tree, this file, and inline docstrings.
  Edit them at the source: the public tree under `oss/` is **generated** by
  `scripts/generate-oss.sh` from `oss/manifest.yaml`, so a change made there is
  overwritten by the next generation. See
  [`docs/oss-branch-model.md`](docs/oss-branch-model.md).
- **Add a data connector** under `file_handler/` (see the existing CSV/Parquet
  connectors for the interface).
- **Add or harden an agent** under `app/agents/`.
- **Extend the deployment surface** — a new cloud provider under
  `app/infra/providers/`, or Helm chart improvements under `deploy/`.
- **Add tests** — see [`docs/testing.md`](docs/testing.md) for the testing tiers
  and conventions.

## Development setup

### Prerequisites

- **Python 3.11 or 3.12.** `pyproject.toml` pins `>=3.11,<3.13`: 3.11 is the
  floor because `app/services/session_service.py` uses `asyncio.timeout`, and
  3.13 is excluded because the CI matrix and the published images are 3.11 and
  3.12 only; nothing in the resolved set has been run on 3.13. The
  container images use `python:3.11-slim`, and the app and the Ray cluster must
  run matching Ray versions — see [`docs/versions.md`](docs/versions.md).
- **Graphviz** (the system package, not just the pip binding) if you are
  touching the planner-graph agent — without the `dot` binary those tests skip
  themselves, which is why CI installs it explicitly.
- For deployment work: `docker`, `kubectl`, `helm` v3+, and `kind` for a local
  cluster. The cloud provider code is present but gated: provisioning managed
  clusters is a commercial capability, so `gcloud` / `aws` / `eksctl` / `az` are
  only needed if you are working on those paths against a commercial build.

### Set up the environment

```bash
git clone https://github.com/guruvaidev/avaloka.git
cd avaloka
./scripts/install.sh                    # creates .venv and installs with --prefer-binary
source .venv/bin/activate               # Windows: .venv\Scripts\activate
```

Use the installer rather than `pip install -r requirements.txt` directly. It
pins the interpreter range, passes `--prefer-binary` so pip cannot silently fall
back to building `cryptography` from source, and is the *same* script
`.github/workflows/ci.yml` runs — so a break in it fails CI instead of being
discovered by the next person to clone the repository.
`python scripts/doctor.py` checks an existing environment and explains what is
wrong with it. Note that `install.sh --help` advertises a `--doctor` flag which
the argument parser does not accept (`scripts/install.sh:60-71`) — it exits
`unknown option`. `--check` is the flag that exists, and it reports the resolved
edition rather than the environment. See
[docs/INSTALL.md](docs/INSTALL.md#check-the-environment-any-time).

Copy the environment template and fill in your own keys — **never commit real
secrets**:

```bash
cp .env.example .env   # then edit; .env is .gitignore'd
```

At minimum you need **one model key** and `SUPABASE_JWT_SECRET` (the API
refuses to start without the latter). The provider defaults to OpenRouter and is
otherwise resolved from whichever key is present — OpenRouter, then Groq, then
OpenAI — so `OPENROUTER_API_KEY` alone is enough; `INFERENCE_PROVIDER` pins it
explicitly, and per-agent overrides are `AVALOKA_<AGENT>_PROVIDER`. The
resolution order and the per-provider quirks are documented in
`app/core/inference.py`. `.env.example` is the list to work from — it carries
58 variables, commented by purpose.

### Run it locally

```bash
# FastAPI backend (the HTTP API)
uvicorn app.api.server:app --host 0.0.0.0 --port 9000 --loop asyncio --reload

# Streamlit UI
streamlit run app/api/streamlit_app.py

# Mission-planning CLI (in-process, no backend required)
python -m app.interfaces.cli.main plan app/sample_data/salaries.csv \
    --goal "Explain what drives salary" --rows 84000000 --json
```

## Project layout

A short orientation — see [`docs/architecture.md`](docs/architecture.md) for the
full map.

| Area | Path | What lives here |
| ---- | ---- | --------------- |
| Agents | `app/agents/` | Planner, Coder, Validator, Execution, Sampling, Profiling, DTA, MTA v1/v2, Visualization, Scheduler, and the evidence layer — Integrity, Evaluation, Claim Verifier |
| HTTP API | `app/api/` | FastAPI server (`server:app`), LangGraph workflow, schemas |
| Graph state | `app/graph/etl_state.py` | The `ETLState` TypedDict shared across agents |
| Execution routing | `app/execution/` | Router, estimator, environment for local/Ray/k8s selection |
| Missions | `app/missions/` | Mission compiler + schema (the canonical intent) |
| Interfaces | `app/interfaces/` | Mission-planning CLI + MCP server + shared `service.py` |
| Serving | `app/serve/inference.py` | Ray Serve inference app |
| Infra | `app/infra/` | `cluster_bootstrap`, `ray_manager`, `deploy_stack`, `providers/` |
| Deployment | `deploy/` | Helm charts, Dockerfiles, kind config, per-cloud values, Makefile |
| Connectors | `file_handler/` | CSV, Excel, Parquet, Avro, Delta, Iceberg, JSON, XML |
| CLI package | `avaloka/` | The `avaloka` command, its mission/firefly engine and the benchmark suite — a separate package from `app/` |
| Scripts | `scripts/` | `install.sh`, `doctor.py`, `generate-oss.sh` |
| Public tree | `oss/` | Generated, not hand-edited — see [`docs/oss-branch-model.md`](docs/oss-branch-model.md) |
| CI | `.github/workflows/` | `ci.yml` (the gate), `images.yml`, and the two live tiers |
| Tests | `tests/` | Unit + integration; see [`docs/testing.md`](docs/testing.md) |

## Coding conventions

- **Style**: follow the surrounding code. Match its naming, docstring style, and
  comment density rather than importing a different house style into one file.
- **Imports of heavy/optional deps** (ray, torch, daft, pyspark, mcp) should be
  **lazy** — imported inside the function that needs them, not at module load —
  so that importing a module for inspection or unit testing does not require the
  whole ML stack. `app/infra/ray_manager.py` and `app/serve/inference.py` are
  the reference patterns.
- **Shell-outs** go through `app.infra.providers.base.run_command`, which returns
  a structured `{status, step_name, message, details}` outcome. Don't call
  `subprocess` directly in deployment code.
- **Cross-interface invariant**: the CLI, MCP server, and REST surface must call
  the *same* functions in `app/interfaces/service.py` and return the *same* JSON
  shape (`planned_to_dict`). If you touch one surface, keep the others in sync —
  there is a test for this.
- **Determinism/fallbacks**: agents should degrade to safe, explicit stubs when
  an LLM or external service is unavailable, rather than crashing. Make missing
  functionality visible, don't silently fake success.
- **License headers**: new source files should carry the short Apache header (see
  [Licensing of contributions](#licensing-of-contributions)).

## Testing

Avaloka uses `pytest`. The suite mixes fast unit tests with cluster- and
cloud-dependent integration tests, gated by markers so the default run stays
hermetic.

The installer leaves out what only the tests need. Install the test extras
first, in the environment the tests run in: DuckDB, scipy and statsmodels
(`recipes`) run the analysis recipes and the skills under `tests/skills`, and
the notebook executor (`recipes-test`) and moto's S3 server (`dev`) cover the
rest. CI installs exactly this. Without it those tests fail on a missing module
rather than pass.

```bash
python -m pip install -e '.[dev,recipes,recipes-test]'
```

```bash
# Fast, hermetic default (no cluster, no cloud, no real LLM)
pytest -m "not cluster and not cloud and not integration"

# A specific area
pytest tests/test_coder_integration.py -v      # coder; marked `integration`, needs a model key
pytest tests/infra/ -v                          # deployment logic

# Cluster / cloud tiers (see docs/testing.md for the full matrix)
export AVALOKA_TEST_KUBE_CONTEXT=kind-avaloka
pytest -m cluster -v
```

Markers (registered in `pytest.ini`): `cloud`, `integration`, `cluster`,
`kuberay`, `kaggle`, `slow`, `defect`, and the prompt-suite tiers `single`,
`multi`, `transfer`, `operations`. `defect` is always paired with
`xfail(strict=True)`, so a confirmed defect's test fails the suite the moment
the defect is fixed and the marker is not removed. Tests that need an external
service (a live cluster, cloud
credentials, an LLM key, a database) must **skip with a specific reason** when
that service is absent — never hang or fail spuriously. Follow the skip patterns
already used across the suite (`pytest.skip(...)`, `pytest.importorskip(...)`,
`@pytest.mark.skipif(...)`).

**Safety when running cluster tests**: never target a non-`kind`/`minikube`
kube-context for destructive operations without `AVALOKA_TEST_ALLOW_CLOUD=1`.
Cluster tests use the `avaloka-test` namespace, never `default`. See the safety
rails in [`docs/testing.md`](docs/testing.md).

**The live tier.** `tests/live/` calls real providers, and is driven only by
the scheduled workflows `.github/workflows/live-provider-weekly.yml` and
`live-local-model-nightly.yml` — never by the pull-request gate, so a provider
outage cannot redden your PR. If you change provider or tool-calling code, say
in the PR that the live tier is the thing that will catch a regression and that
it runs on a schedule rather than on merge.

New behavior should come with tests. Bug fixes should come with a regression
test that fails before the fix.

## Commit and PR conventions

- **Branch** off `main` (or the active development branch); open a pull request
  rather than committing directly to `main`.
- **Conventional-commit style** subject lines are used across the history, e.g.
  `feat(k8s): ...`, `fix(mta): ...`, `docs(readme): ...`.
- **Keep concerns separate.** Don't bury a chart rewrite inside a "add tests"
  commit — reviewers should be able to review development and tests
  independently.
- **PR descriptions** should state: what changed, which files carry the real
  regression risk (vs. purely additive files), how you verified it, and the
  **actual** test result (how many passed/skipped and why). Do not describe a
  test run as successful unless it was run and passed.
- **Do not commit** `.env`, credentials, service-account JSON, or generated
  artifacts.

## Licensing of contributions

Avaloka is licensed under the [Apache License 2.0](LICENSE). By submitting a
contribution, you agree that your contribution is licensed under the same terms,
per Section 5 of the license ("Submission of Contributions").

New source files should carry the standard header:

```python
# Copyright 2026 Avaloka.ai Authors
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
```

If you modify an existing file materially, add a note that you changed it (the
license's redistribution clause 4b) — a line in the PR description is enough.


## Sign your work

Every commit needs a `Signed-off-by` line certifying the
[Developer Certificate of Origin](https://developercertificate.org/) — that you
wrote the change, or have the right to contribute it under this project's
licence:

```bash
git commit -s -m "your message"
```

which appends:

```
Signed-off-by: Your Name <your.email@example.com>
```

Use your real name and a working email. There is **no CLA** — a DCO sign-off is
all we ask, deliberately: it is a statement you can make in one flag rather than
a document you have to get signed.

Forgot on the last commit: `git commit --amend -s`. On several:
`git rebase --signoff HEAD~<n>`.

---

## Project Structure

```text
avaloka/
├── app/
│   ├── agents/                    # Core agent implementations
│   │   ├── planner.py             # User-facing planning agent (with persistence tools)
│   │   ├── planner_graph_agent.py # DAG visualisation agent
│   │   ├── summarizer.py          # JSON summary generation
│   │   ├── infra_agent.py         # Infrastructure provisioning
│   │   ├── coder.py               # Python code generation
│   │   ├── validator.py           # Three-layer code validation
│   │   ├── scheduler.py           # Celery/RedBeat task scheduling
│   │   ├── execution_agent.py     # Local / K8s / Ray code execution
│   │   ├── visualization_agent.py # Chart generation
│   │   ├── sampling_agent.py      # pandas/PyArrow dataset sampling
│   │   ├── sampling_agent_v2.py   # MCP-based sampling (database-agnostic)
│   │   ├── sampling_agent_daft.py # Daft-powered portfolio sampling with profiling
│   │   ├── sampling_async.py      # Async quick-sample helper
│   │   ├── sampling_persistence.py # Supabase-backed profile cache
│   │   ├── profiling_agent.py     # Semantic data profiling (domain, quality, column ranking)
│   │   ├── integrity_agent.py     # Leakage, duplicate splits, temporal leakage
│   │   ├── evaluation_agent.py    # Cross-validated scoring vs. a mandatory baseline
│   │   ├── claim_verifier.py      # Prose checked against computed numbers (no LLM)
│   │   ├── pii_agent.py           # PII detection and keyed hashing
│   │   ├── model_training_agent.py # MTA v1 orchestration node
│   │   ├── state.py               # CodingAgentState TypedDict
│   │   ├── mta/                   # MTA v1 modules
│   │   │   ├── mlflow_integration.py
│   │   │   ├── config_manager.py
│   │   │   ├── pytorch_trainer.py
│   │   │   ├── onnx_exporter.py
│   │   │   ├── training_task.py
│   │   │   ├── model_types.py
│   │   │   ├── error_types.py
│   │   │   ├── code_analyzer.py
│   │   │   ├── task_builder.py
│   │   │   └── state_extractor.py
│   │   ├── mta_v2/                # MTA v2 – Ray + GCP inference
│   │   │   ├── agent.py           # LLM tool-calling agent (plan/train/deploy)
│   │   │   ├── ray_trainer.py     # Ray distributed training
│   │   │   ├── local_trainer.py   # Local fallback training
│   │   │   ├── mlflow_manager.py  # MLflow experiment & model registry
│   │   │   ├── inference.py       # Inference pipeline
│   │   │   ├── inference_service_manager.py # GKE deployment + API gateway lifecycle
│   │   │   ├── model.py           # Model wrapper
│   │   │   ├── schema.py          # Pydantic schemas (HyperparameterConfig, RayConfig, etc.)
│   │   │   ├── utils.py
│   │   │   ├── loader/            # SQL and URL data loaders
│   │   │   ├── gcp/               # GCP operations (13 modules)
│   │   │   │   ├── create_api_gateway.py    # API Gateway provisioning & API key management
│   │   │   │   ├── run_inference_service.py # GKE inference service deployment
│   │   │   │   ├── create_gke_cluster.py
│   │   │   │   ├── create_ray_cluster.py
│   │   │   │   ├── submit_ray_job.py
│   │   │   │   └── ...
│   │   │   ├── inference_service_image/  # Containerized inference service
│   │   │   │   ├── server.py             # FastAPI inference server
│   │   │   │   ├── inference.py
│   │   │   │   ├── model.py
│   │   │   │   ├── mlflow_manager.py
│   │   │   │   ├── schema.py
│   │   │   │   └── gcp/                  # GCP ops mirror (inside container)
│   │   │   └── training_docker_image/    # Containerized Ray training job
│   │   └── data_transfer_agent/   # Daft-based ETL code generation
│   │       ├── data_transfer_agent.py
│   │       ├── daft_coder.py
│   │       ├── daft_execution.py
│   │       ├── daft_validator.py
│   │       └── dta_state.py
│   ├── api/                       # HTTP API and workflow
│   │   ├── server.py              # FastAPI backend (sessions, uploads, asset retrieval)
│   │   ├── workflow.py            # LangGraph workflow orchestration
│   │   ├── graph_runtime.py       # Graph execution runtime
│   │   ├── langgraph_app.py       # LangGraph app setup
│   │   ├── schemas.py             # Pydantic request/response schemas
│   │   ├── cloud_connections.py   # Cloud storage connection helpers
│   │   ├── helpers.py             # API utility functions
│   │   └── config.py              # API configuration
│   ├── graph/                     # State management
│   │   └── etl_state.py           # ETLState TypedDict (~156 annotated fields)
│   ├── execution/                 # Execution routing
│   │   ├── router.py              # local / Ray / k8s selection from plan + fidelity
│   │   ├── estimator.py           # cost & runtime estimation
│   │   └── environment.py         # environment detection
│   ├── missions/                  # Canonical mission model
│   │   ├── compiler.py            # intent → DataMission
│   │   └── schema.py
│   ├── interfaces/                # Front doors sharing one core
│   │   ├── service.py             # shared plan_mission / planned_to_dict
│   │   ├── cli/main.py            # mission-planning CLI (`python -m app.interfaces.cli.main`)
│   │   └── mcp/server.py          # MCP server exposing the same tools
│   ├── serve/                     # Serving
│   │   └── inference.py           # Ray Serve inference app (app.serve.inference:app)
│   ├── infra/                     # Infrastructure & multi-cloud deployment
│   │   ├── cluster_bootstrap.py   # provision|connect driver
│   │   ├── install_k8s.py         # preflight + KubeRay operator install
│   │   ├── ray_manager.py         # Ray/KubeRay lifecycle (RayCluster, RayService, connect)
│   │   ├── deploy_stack.py        # build/side-load images + helm upgrade --install
│   │   ├── cloud_provisioner.py   # cluster lifecycle dispatch
│   │   ├── k8s_invoker.py         # Kubernetes operations
│   │   ├── providers/             # ClusterProvider abstraction
│   │   │   ├── factory.py         # local | gcp | aws | azure
│   │   │   ├── local_kind.py      # kind (Kubernetes-in-Docker)
│   │   │   ├── gcp_gke.py         # Google Kubernetes Engine
│   │   │   ├── aws_eks.py         # Amazon EKS
│   │   │   ├── azure_aks.py       # Azure Kubernetes Service
│   │   │   └── base.py            # run_command + provider interface
│   │   └── manifests/             # Helm values (Postgres, Kafka, etc.)
│   ├── core/                      # Shared runtime utilities
│   │   ├── celery_app.py          # Celery/RedBeat scheduler backend
│   │   ├── cache.py               # Redis cache with circuit-breaker
│   │   ├── storage.py             # GCS / S3 blob store abstraction (IBlobStore)
│   │   └── settings.py            # Pydantic settings
│   ├── mcp_server/                # Multi-tenant MCP server
│   │   ├── multi_tenant_mcp_server.py
│   │   └── customer_dbs.py
│   ├── rag/                       # RAG-powered code retrieval
│   │   ├── daft_ingest.py
│   │   ├── daft_retrieval.py
│   │   └── daft_embeddings/
│   ├── services/                  # Application services
│   │   ├── persistence_service.py # Async asset persistence (cloud storage + GitHub registry)
│   │   ├── session_service.py     # Thread-based session store
│   │   └── storage_service.py     # Storage abstraction layer
│   └── sample_data/               # A handful of small sample CSVs
├── file_handler/                  # File-format connectors
│   ├── handler.py                 # Unified format dispatcher
│   ├── csv_connector.py
│   ├── excel_connector.py         # Excel / xlsx / xls support
│   ├── parquet_connector.py
│   ├── avro_connector.py
│   ├── delta_connector.py
│   ├── iceberg_connector.py
│   ├── json_connector.py
│   └── xml_connector.py
├── tests/                         # Test suite (~270 modules)
│   ├── sampler/                   # Sampling agent tests
│   ├── infra/                     # Infrastructure tests
│   ├── execution-agent/           # Execution agent tests
│   ├── test_mta_agent.py          # MTA v1 agent tests
│   ├── test_mta_training.py       # MTA v1 training tests
│   ├── test_mta_v2_*.py           # MTA v2 tests (unit, training, agent flows)
│   ├── test_daft*.py              # Daft / DTA / RAG tests
│   ├── test_ray*.py               # Ray execution tests
│   ├── test_profiling_agent_standalone.py
│   ├── test_mcp_server_integration.py
│   ├── test_scheduler_integration.py
│   ├── test_wbs06_asset_persistence.py # Asset persistence tests
│   ├── test_connectors.py         # File connector tests
│   ├── live/                      # Live-provider tier (scheduled CI only)
│   └── test_*.py                  # Integration and E2E tests
├── deploy/                        # Kubernetes deployment
│   ├── Makefile                   # make up / connect / status / down
│   ├── clusters/kind-cluster.yaml # local kind topology
│   ├── docker/                    # Dockerfile.avaloka, Dockerfile.ray
│   ├── helm/avaloka/              # avaloka app Helm chart
│   ├── helm/ray/                  # RayCluster + RayService CRs
│   └── avaloka/values/            # per-cloud overlays (gke/eks/aks/minikube/onprem)
├── avaloka/                       # The `avaloka` CLI package (separate from app/)
│   ├── cli.py                     # analyze | train | chat | batch | infer |
│   │                              #   deploy | coordinate | benchmark | version
│   ├── fireflies/                 # The nine specialist clones
│   ├── benchmark/                 # `python -m avaloka.benchmark run`
│   ├── io/                        # loader.py (formats) + sources.py (URIs)
│   └── missions.py                # run_analyze / run_train
├── scripts/                       # install.sh, doctor.py, generate-oss.sh
├── oss/                           # Generated public tree + manifest.yaml (do not hand-edit)
├── .github/workflows/             # ci.yml (the gate), images.yml, the two live tiers
├── ui/                            # React.js web UI (built with Lovable) + local Supabase
├── docs/                          # Architecture, deployment, API, CLI guides
│   └── research/                  # Research paper: draft, ICLR source, PDF
├── requirements.txt               # Python dependencies
├── pyproject.toml                 # Package metadata; pins Python >=3.11,<3.13
├── deploy/compose/docker-compose.scheduler.yml   # Celery/RedBeat + Redis stack
├── langgraph.json                 # LangGraph CLI config
├── deploy/k8s/kind-ray-local-multi.yaml          # Kind cluster config for local Ray
└── CONTRIBUTING.md                # This file
```

---
