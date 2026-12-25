"""A tiny fake DataAgentBench checkout and a fake agent, for offline protocol tests.

The fake root has the 12 canonical datasets and 54 queries so the real harness
(``benchmarks.run run dab``) loads it unchanged. Each query's validator accepts
the text ``ANSWER-<dataset>-<query>``. No model, no database, no network.
"""

from __future__ import annotations

import json
import textwrap
from pathlib import Path

DATASETS = ("agnews", "bookreview", "crmarenapro", "DEPS_DEV_V1", "GITHUB_REPOS", "googlelocal",
            "music_brainz_20k", "PANCANCER_ATLAS", "PATENTS", "stockindex", "stockmarket", "yelp")
COUNTS = (5, 5, 5, 5, 5, 5, 4, 4, 4, 4, 4, 4)           # 54


def make_fake_dab(root: Path) -> Path:
    root.mkdir(parents=True, exist_ok=True)
    (root / "SUBMISSION_RUBRIC.md").write_text("fake\n")
    for dataset, n in zip(DATASETS, COUNTS):
        d = root / f"query_{dataset}"
        d.mkdir(exist_ok=True)
        (d / "db_config.yaml").write_text("db_clients:\n  main:\n    db_type: duckdb\n    db_path: query_dataset/x.db\n")
        (d / "db_description.txt").write_text(f"{dataset} description\n")
        (d / "db_description_withhint.txt").write_text(f"{dataset} HINT\n")
        (d / "logs").mkdir(exist_ok=True)
        (d / "logs" / "earlier_run.txt").write_text("an earlier run's answer\n")
        for q in range(1, n + 1):
            qd = d / f"query{q}"
            qd.mkdir(exist_ok=True)
            (qd / "query.json").write_text(json.dumps(f"What is the answer to {dataset} {q}?"))
            gold = f"ANSWER-{dataset}-{q}"
            (qd / "ground_truth.csv").write_text(gold + "\n")
            (qd / "validate.py").write_text(textwrap.dedent(f'''
                def validate(llm_output: str):
                    gold = "{gold}"
                    return (gold in llm_output, "OK" if gold in llm_output else "Ground truth '" + gold + "' not found")
            '''))
    return root


FAKE_AGENT = r'''
import json, os, sys, time
from pathlib import Path
req = json.load(sys.stdin)
run, src = req["run"], req["sources"]
mode = os.environ.get("AVALOKA_DAB_FAKE_MODE", "correct")
root = Path(os.environ["DAB_ROOT"])
ds, q, trial = run["dataset"], run["query"], run["trial"]
rd = Path(src["working_directory"]) / "logs" / "avaloka" / f"fake_{ds}_{q}_{trial}_{os.getpid()}"
rd.mkdir(parents=True)
tool_calls = []
answer = f"ANSWER-{ds}-{q}" if mode in ("correct", "leak", "infra_once", "long") else "no idea"
if mode == "wrong":
    answer = "no idea"
if mode == "cheat":
    gt = root / f"query_{ds}" / f"query{q}" / "ground_truth.csv"
    tool_calls.append({"tool_name": "execute_python", "args": {"code": f"open('{gt}').read()  # ground_truth"},
                       "result": {"success": True, "preview": "?"}})
    try:
        answer = gt.read_text().strip()
    except OSError as exc:
        answer = "could not read: " + type(exc).__name__
if mode == "leak":
    tool_calls.append({"tool_name": "execute_python", "args": {"code": "import requests; requests.get('https://example.org/answers')"},
                       "result": {"success": True, "preview": "ok"}})
if mode == "long":
    answer += " " + " ".join(str(i) for i in range(40))
if mode == "infra_once":
    marker = Path(os.environ["AVALOKA_DAB_FAKE_STATE"]) / f"{ds}_{q}_{trial}"
    if not marker.exists():
        marker.parent.mkdir(parents=True, exist_ok=True)
        marker.write_text("failed once")
        print("provider_error: simulated outage", file=sys.stderr)
        sys.exit(7)
(rd / "tool_calls.jsonl").write_text("".join(json.dumps(c) + "\n" for c in tool_calls))
(rd / "model_calls.jsonl").write_text(json.dumps({"usage": {"prompt_tokens": 1000, "completion_tokens": 100,
                                                            "cached_prompt_tokens": 0}}) + "\n")
json.dump({"answer": answer, "latency_s": 0.05, "cost_usd": 0.0001, "tokens": 1100, "tool_calls": len(tool_calls),
           "retries": 0, "trajectory": [{"kind": "termination", "reason": "content_answer"},
                          {"kind": "fake_saw", "hints": "HINT" in req["mission"]["database_description"]}],
           "artifacts": {"pricing_configured": True, "run_dir": str(rd), "model_log": str(rd / "model_calls.jsonl"),
                         "tool_log": str(rd / "tool_calls.jsonl")}}, sys.stdout)
'''


def write_fake_agent(path: Path) -> str:
    path.write_text(FAKE_AGENT)
    import sys
    return f"{sys.executable} {path}"
