---
name: classification-with-baseline
version: '1.0'
status: ready
description: Train a classifier for a yes/no or multi-class outcome and report it only against the trivial baseline
  it must beat, with every metric computed on rows the model never saw.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 8
- 14
- 32
- 56
- 86
roles:
  required:
  - role: outcome
    hints:
    - converted
    - closed_won
    - churned
    - defaulted
    - outcome
    - label
  - role: measure
    hints:
    - tenure
    - usage
    - spend
    - score
    - count
    - amount
  optional:
  - role: dimension
    hints:
    - segment
    - region
    - channel
    - plan
  - role: timestamp
    hints:
    - date
    - created_at
    - snapshot_date
  - role: unit_id
    hints:
    - customer_id
    - account_id
    - opportunity_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: leakage
  uses: primitive:avaloka.stats.detect_target_leakage
  lane: online
  after:
  - profile
- id: baseline
  uses: primitive:sklearn.dummy.DummyClassifier
  params:
    strategy: most_frequent
  lane: online
  after:
  - leakage
- id: train
  uses: primitive:avaloka.modeling.train_candidates
  params:
    task: classification
    test_size: 0.25
    split_strategy: stratified
  lane: online
  after:
  - baseline
- id: score
  uses: primitive:sklearn.metrics.roc_auc_score
  lane: online
  after:
  - train
- id: macro_f1
  uses: primitive:sklearn.metrics.f1_score
  params:
    average: macro
  lane: online
  after:
  - score
- id: confusion
  uses: primitive:sklearn.metrics.confusion_matrix
  lane: online
  after:
  - macro_f1
checks:
- id: baseline_to_beat
  guard: The majority-class (or prior) baseline is scored on the holdout before any model, and the report shows
    both side by side. A model whose macro-F1 is within fold noise of the baseline is reported as "no better than
    the baseline", not deployed.
- id: leakage_safe_split
  guard: The leakage audit runs first; a column it quarantines is dropped from the features and the drop is disclosed.
- id: class_balance
  guard: The holdout is stratified on the target (or temporal when a time column exists) and holds at least 25%
    of rows or 200 rows, whichever is larger. Macro-F1 is reported next to accuracy whenever the classes are unequal,
    so a majority guess cannot read as a good model.
- id: grouped_cv
  guard: Accuracy, macro-F1, AUC and the confusion matrix are computed on the holdout only; a training-set score
    is never reported.
- id: declared_before_running
  guard: The split and model seeds are in the report so the numbers can be rerun.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.classification_with_baseline:dataset
  seed: 20261129
  planted_truth:
  - id: majority_share
    kind: value
    description: planted majority_share = 0.7
  - id: min_macro_f1_gain
    kind: value
    description: planted min_macro_f1_gain = 0.2
  - id: min_auc
    kind: value
    description: planted min_auc = 0.8
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- Which open opportunities are likely to close this quarter?
- Can we predict which applications will be approved from the intake fields?
- What does a model add over always guessing 'no'?
references:
- supervised classification
- baselines
- target leakage
- cross-validation
---
## Use when

The question is "which of these will <happen>?" with a labelled column to learn
from: deals that close, payers that default, visitors that convert. Not for a
rare class under ~5% (use `class_imbalance`), not for churn, fraud or transaction
anomalies, which have their own deep skills (`churn`, `fraud`, `anomaly_iforest`).

## Clarify first

- Which column is the label, and which value is the "positive" outcome.
- Whether rows are one per entity or repeated over time (repeats need a grouped split).
- Any column known only after the outcome (it is leakage, not a feature).

## Method

1. `recipe:profile` for roles, cardinality and the target's class shares.
2. Leakage audit over every candidate feature; quarantined columns are dropped.
3. Stratified 75/25 split (temporal when a time column exists).
4. The baseline: predict the majority class; accuracy and macro-F1 on the holdout.
5. The candidate panel from `avaloka.modeling.train_candidates` (linear, forest,
   boosting); the winner by cross-validated macro-F1 with fold noise shown.
6. Holdout AUC, macro-F1, accuracy, confusion matrix; the same for the baseline.

## Statistical guards

See `checks`: baseline first, leakage audit first, stratified holdout, metrics on
the holdout only, macro-F1 beside accuracy, "no better than baseline" said plainly,
seeds recorded.

## Report

Headline: "<model> reaches macro-F1 <f> (AUC <auc>) on <n> held-out rows against a
baseline of <f0>; the baseline's accuracy is already <a0>." Then the baseline-vs-model
table, the confusion matrix, and caveats (dropped columns, class shares, fold noise).
