# Documentation map

What each document is for, and who it is written for. If you are not sure where
to start: **[README.md](../README.md)** for what Avaloka is,
**[INSTALL.md](INSTALL.md)** to get it running.

## Start here

| Document | For | What it is |
| --- | --- | --- |
| [README.md](../README.md) | everyone | What Avaloka is, the agent roster, a five-minute quickstart, and what is actually proven about it |
| [releases/2.0.md](releases/2.0.md) | everyone, upgraders | What is new in 2.0: the swarm in every edition, the agent trace, isolated code execution, local-first memory, and what to know when upgrading from 1.6 |
| [INSTALL.md](INSTALL.md) | anyone installing | Requirements, `scripts/install.sh`, editions, offline/air-gapped install, and the first-run failures that do not name their own cause |
| [USER_GUIDE.md](USER_GUIDE.md) | people using the product | What is new in 2.0, then signing in, uploading data, running a swarm, reading the agent trace, connecting your own storage, asking questions. No Kubernetes, no code. Also as a PDF |
| [README_CLI.md](../README_CLI.md) | terminal users | The `avaloka` command — analyze, train, chat, batch, infer, deploy, coordinate, benchmark |
| [cli-user-guide.html](cli-user-guide.html) | terminal users | Every `avaloka` command and option with worked examples and a `--debug` transcript; generated from the CLI's help by `scripts/gen_cli_guide.py` and checked by `tests/avaloka/test_cli_guide.py` |
| [DEMO_GUIDE.md](DEMO_GUIDE.md) | anyone presenting Avaloka | Step-by-step 5, 15 and 30-minute demos for data scientists, analysts and data engineers, in the web app (quickstart) and the CLI, with what not to claim |

## Running it

| Document | For | What it is |
| --- | --- | --- |
| [deployment.md](deployment.md) | operators | Helm chart, kind quick start, images and tags, Ray/KubeRay, storage, upgrades, verification |
| [deploy/eks-aks-live-test.md](deploy/eks-aks-live-test.md) | operators | A cost-capped, fully reversible live test of the chart on EKS and AKS: prerequisites, test principal, cost, teardown proof |
| [operations.md](operations.md) | operators | Day-two concerns: artefact persistence, MLflow, retries, inference-service lifecycle |
| [versions.md](versions.md) | operators, auditors | The single source of truth for pinned versions — Python, the dependency set, Kubernetes, and which container tags exist on the registry |
| [EDITIONS.md](EDITIONS.md) | evaluators, operators | What the open-source edition includes, what is withheld, and which gates are enforced in code rather than by absence |

## Understanding it

| Document | For | What it is |
| --- | --- | --- |
| [architecture.md](architecture.md) | engineers, reviewers | The deepest document here: the LangGraph agent graph node by node, the memory tiers, provider resolution, the dependency matrix, and a changelog of design decisions |
| [TECHNICAL_USER_GUIDE.md](TECHNICAL_USER_GUIDE.md) | technical users, integrators | The product explained to someone who will push on it — what 2.0 adds and how each piece is reached, capabilities, the trust chapter, configuration, troubleshooting. Also as a PDF |
| [api.md](api.md) | integrators | The HTTP surface: authentication (and the exact env var it needs), the routes, and how to mint a token that verifies |
| [cli.md](cli.md) | integrators | The *planning* CLI (`python -m app.interfaces.cli.main`) and the MCP server tools — a different tool from the `avaloka` command above |
| [skills/README.md](skills/README.md) | developers | The analysis-skills catalogue: what a skill is, the contract, which of the 112 are ready and which are planned. Nothing runs a skill yet |
| [context-memory.md](context-memory.md) | engineers on the memory plane | Subsystem notes for the four memory layers: modules, configuration, timeouts and their history. Implementation detail, not a user guide |
| [upgrade-l4-pgvector.md](upgrade-l4-pgvector.md) | operators enabling Layer 4 on pgvector | Why not to swap `postgres:16-alpine` for a pgvector image under an existing volume (measured), the opt-in separate Postgres, dump/restore, Milvus re-embed |

## Evidence

| Document | For | What it is |
| --- | --- | --- |
| [benchmarks.md](benchmarks.md) | evaluators | The in-repo benchmark: what it measures, what it does not, and how to re-run it |
| [model-routing-cost.md](model-routing-cost.md) | operators choosing models | Per-agent model routing and what it costs. Read its caveat on the accuracy numbers |
| [testing.md](testing.md) | contributors | The test tiers, the eleven pytest markers, the live provider tier, and how to run each |
| [test-reports/](test-reports/) | reviewers | Dated measurement records — [reliability](test-reports/1.6-reliability-measurements.md), [three-pillar coverage](test-reports/three-pillar-coverage.md) and the [1.6 test integrity review](test-reports/1.6-test-integrity-review.md). Snapshots, not current state |
| [TEST_PLAN-1.6.md](TEST_PLAN-1.6.md) | the test lead | The 1.6 master test plan — sheet assignments for a manual pass |

## Contributing

| Document | For | What it is |
| --- | --- | --- |
| [CONTRIBUTING.md](../CONTRIBUTING.md) | contributors | Environment setup, the house style, how to run the suite, the project layout, and how to sign your work |
| [CHANGELOG.md](../CHANGELOG.md) | upgraders | What changed, release by release; 2.0.0 is the current heading |
| [oss-branch-model.md](oss-branch-model.md) | maintainers | How the public `main` is generated from the development tree, what is withheld, and the invariants that block a bad push |
| [SECURITY.md](../SECURITY.md) | everyone | How to report a vulnerability. **Defect status lives in the issue tracker, not in `docs/`** |

## Proposals, not product

[design/](design/) holds design documents for work that is **proposed and not
built**: [AGENT_EXPERIENCE.md](design/AGENT_EXPERIENCE.md),
[LOOP_GRAPH_AND_CATALOG.md](design/LOOP_GRAPH_AND_CATALOG.md) and
[TELEMETRY.md](design/TELEMETRY.md), each with a `.docx` rendering and a
[README](design/README.md) explaining how the two are kept in step. Several cite
paths that exist on other branches; those citations carry a branch note. Nothing
in that directory describes shipped behaviour.

## Elsewhere

- **[ACKNOWLEDGEMENTS.md](ACKNOWLEDGEMENTS.md)** — the people whose work
  Avaloka's design draws on, with links to their own pages.
- **[research/](research/)** — the paper and its figures. Maintained separately
  from this set; the PDFs here predate a citation fix noted in its own README.
- **The PDFs in this directory.** `Avaloka-AI-2.0-User-Guide.pdf` and
  `Avaloka-AI-2.0-Technical-User-Guide.pdf` are renderings of the two guides,
  built by `scripts/build_guide_pdfs.sh` (pandoc and headless Chrome); where
  they disagree with the Markdown above, the Markdown is current.
  `Avaloka-Research-Paper.pdf` is a compiled copy of the paper — see
  `research/README.md` for which revision.
- **[images/](images/)** — image assets for the docs. The user-guide
  screenshots under `images/user-guide/` are **not yet captured**: the previous
  set was shot against an earlier UI, so the guides describe the interface in
  words instead.

## Retired

Removed in the 1.6 documentation refresh, and still in git history:
`OSS_LAUNCH_READINESS.md` (a launch plan for a date that has passed, naming
internal project identifiers), `TEST_PLAN-1.5.2.md` and `TEST_REPORT-1.5.2.md`
(QA material for a branch two releases gone, most of its blockers now false),
and `TASK-conversational-friendliness.md` (an internal ticket). See
[oss-branch-model.md](oss-branch-model.md) for why each went.
