# Known-answer suite

A fixed set of 39 questions whose right answers are computed independently of
Avaloka, each run N times. It exists to answer a question the other benchmarks
leave open: when the system gives a number, is it the right number, is it the same
number every time, and does it say so when the data cannot support one?

The full description (cases, tolerances, classes, adapters, how to add a case) is
in `avaloka/benchmark/known_answer/README.md`. In short:

```bash
python -m avaloka.benchmark run --family known_answer                 # hermetic, a scripted fake
python -m avaloka.benchmark run --family known_answer --live --adapter model --model ollama/gpt-oss:20b
python -m avaloka.benchmark run --family known_answer --live --adapter dataquery --model ollama/granite4:3b
```

What a run reports, and what it does not:

* **Measured**: correctness against the oracle, identity across runs, refusal
  accuracy on the must-flag cases, and the confident-wrong-number rate (the headline).
* **Not measured by the hermetic run**: any real system. The default run uses a
  scripted fake and only proves the harness grades, classifies and fails correctly.
* **Which adapter**: a score means nothing without it. `analyze` is the deterministic
  planner (no model), `model` is a model alone, `dataquery` is the product's data
  agent with tools over the tables. State the adapter, the model and the date with
  every number.
* **Unparsed**: a reply that cannot be read is counted apart from a wrong answer
  (`unparsed_runs`, `accuracy_of_parsed`), so a formatting or extraction limit is not
  read as a product verdict.
* **Cost**: `model` and `dataquery` meter every call (tokens, cost, latency, tool
  calls) and append it to a spend log. A paid provider needs `--budget`, the DAB
  protocol runner's budget guard, and is refused on a Groq rate card older than 14
  days; the spend counts toward the same cap as the DAB cells.
