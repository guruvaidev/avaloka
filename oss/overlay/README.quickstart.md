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
