# Examples

This directory is an entry point only. The sample data and the quickstart live
where the product uses them.

## Try it with sample data

| File | What it is |
| --- | --- |
| [avaloka/examples/churn.csv](../avaloka/examples/churn.csv) | 1,200 customers with a `churned` target; good for training, leakage checks and the swarm |
| [app/sample_data/salaries.csv](../app/sample_data/salaries.csv) | The smallest possible upload |
| [app/sample_data/healthcare_dataset.csv](../app/sample_data/healthcare_dataset.csv) | A table for a training run |
| [app/sample_data/Global_YouTube_Statistics.csv](../app/sample_data/Global_YouTube_Statistics.csv) | Public dataset for analysis and charts |

```bash
avaloka analyze app/sample_data/salaries.csv --goal "what drives salary here?"
```

## Quickstart

- The web app on a laptop: the Quickstart section of the [README](../README.md), driven by
  [scripts/quickstart.sh](../scripts/quickstart.sh) and
  [docker-compose.quickstart.yml](../docker-compose.quickstart.yml)
- The command line: [README_CLI.md](../README_CLI.md)
- Walkthroughs with these files: [docs/DEMO_GUIDE.md](../docs/DEMO_GUIDE.md)
- Install and first-run problems: [docs/INSTALL.md](../docs/INSTALL.md)
