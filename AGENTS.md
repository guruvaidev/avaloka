# Guide for coding agents

Read [CONTRIBUTING.md](CONTRIBUTING.md) first; it is the authority. This file is
the short version for automated assistants.

## Set up and test

```bash
./scripts/install.sh && source .venv/bin/activate
python -m pip install -e '.[dev,recipes,recipes-test]'
pytest -m "not cluster and not cloud and not integration"   # hermetic default
```

- Python is 3.11 or 3.12 only (`pyproject.toml`).
- Tests that need a cluster, cloud account, model key or database must skip with
  a specific reason when it is absent. Do not make them hang or fail.
- Run the tests for the area you touched before claiming a change works, and
  show the failing case now passing.
- See [docs/testing.md](docs/testing.md) for the cluster and cloud tiers.

## Layout

| Path | What is there |
| --- | --- |
| `app/` | HTTP API, LangGraph agents, inference routing, storage, executor |
| `avaloka/` | The `avaloka` command-line package |
| `ui/` | Web front end |
| `deploy/` | Helm chart and compose files |
| `telemetry_service/` | Telemetry ingest service |
| `tests/` | Test suite |
| `docs/` | Documentation; [docs/README.md](docs/README.md) is the index |

## Rules

- Never commit secrets, keys, tokens or `.env` files. Use `.env.example` as the template.
- Privacy: no customer data, and no customer column or file names, in telemetry,
  logs or fixtures. See [docs/privacy-and-egress.md](docs/privacy-and-egress.md).
- Do not hardcode infrastructure addresses as defaults; default to localhost.
- Do not add dependencies without a reason stated in the pull request.
- Match the surrounding code's style, naming and comment density.
- Sign off every commit (`git commit -s`); see the DCO section of
  [CONTRIBUTING.md](CONTRIBUTING.md).
- Keep pull requests small and focused, and describe what you ran.
- Report vulnerabilities privately per [SECURITY.md](SECURITY.md), never in an issue.
