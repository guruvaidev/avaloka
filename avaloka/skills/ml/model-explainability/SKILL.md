---
name: model-explainability
version: '1.0'
status: ready
description: Say which features a trained model relies on and how its prediction moves with each, using holdout
  permutation importance and partial dependence, with the limits of that reading stated.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 80
- 26
roles:
  required:
  - role: outcome
    hints:
    - y
    - outcome
    - churned
    - revenue
  - role: measure
    hints:
    - tenure
    - usage
    - price
    - spend
  optional:
  - role: dimension
    hints:
    - segment
    - region
    - plan
  - role: unit_id
    hints:
    - customer_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: train
  uses: primitive:avaloka.modeling.train_candidates
  lane: online
  after:
  - profile
- id: importance
  uses: primitive:sklearn.inspection.permutation_importance
  params:
    n_repeats: 10
    true: holdout
  lane: online
  after:
  - train
- id: dependence
  uses: primitive:sklearn.inspection.partial_dependence
  params:
    grid_resolution: 20
    top_features: 3
  lane: online
  after:
  - importance
- id: collinearity
  uses: primitive:avaloka.stats.correlation_pairs
  lane: online
  after:
  - dependence
checks:
- id: grouped_cv
  guard: Permutation importance is computed on held-out rows, never on the rows the model was fitted to.
- id: interval_coverage_backtested
  guard: At least 10 permutation repeats; each importance is reported with its standard deviation and two features
    within one deviation are called a tie.
- id: collinearity_reported
  guard: When two features correlate above 0.8 the report says importance is shared between them and may understate
    both.
- id: causal_wording
  guard: A partial-dependence slope is described as "the model's prediction rises with", never as the feature's
    effect on the outcome.
- id: effect_size_reported
  guard: A feature whose importance is below its own standard deviation is reported as "no measurable contribution".
- id: scope_limit_stated
  guard: Local per-row explanations are out of scope until the explain.shap primitive ships; the report says so
    when asked for them.
outputs:
- metric
- chart
- table
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.model_explainability:dataset
  seed: 20261129
  planted_truth:
  - id: importance_order
    kind: set
    description: planted importance_order = ["x1", "x2", "x3"]
  - id: x1_pd_sign
    kind: label
    description: planted x1_pd_sign = "positive"
questions:
- What is the churn model actually paying attention to?
- How does predicted revenue move with discount depth in this model?
- Are tenure and account age double-counting the same thing?
references:
- permutation importance
- partial dependence
- model selection
---
## Use when

A model exists (from `classification_with_baseline`, `regression_with_baseline` or a
deep skill) and the question is "what is it using?" or "how does the prediction move
with price?". For coefficient-level drivers of an outcome use `ols_diagnostics` or
`logistic_drivers`; for a single row's explanation wait for the planned `explain.shap`.

## Clarify first

- Which model and which holdout; importance on training rows is not accepted.
- Whether the asker wants global drivers or per-row reasons (the latter is planned).
- Features known to be proxies for each other.

## Method

1. Train (or load) the model and keep the holdout.
2. Permutation importance on the holdout, 10 repeats, mean and standard deviation.
3. Partial dependence for the top three features on a 20-point grid.
4. Correlated pairs among features so shared importance is visible.

## Statistical guards

See `checks`: holdout only; repeats with spread and ties called; the collinearity
caveat; partial dependence read as the model's behaviour, not the world's; a noise
floor; SHAP deferred.

## Report

Headline: "The model relies most on <f1> (importance <i1> ± <s1>), then <f2>; <f3>
contributes nothing measurable. Predictions rise with <f1>." Then the importance bars,
the dependence curves, the correlated-pairs table and caveats.
