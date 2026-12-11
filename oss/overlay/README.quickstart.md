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

> **Try your demo questions first.** `granite4:3b` can send analysis questions
> to the training route. Avaloka overrides this for common English analysis
> requests that name a column; other phrasings can still be misrouted. Before
> that override existed, a measurement saw about 30% of short
> statistics questions such as `what is the mean of age` go to training. The
> questions these docs suggest have not been run on `granite4:3b` since.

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
