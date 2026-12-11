---
name: validation-design
version: '1.0'
status: ready
description: Choose how a model is validated from the data's structure — stratified folds for independent rows,
  grouped folds when an id repeats, forward-chaining splits when time matters — and show the optimism the wrong
  scheme would have produced.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 79
roles:
  required:
  - role: outcome
    hints:
    - renewed
    - churned
    - label
    - outcome
  - role: measure
    hints:
    - x
    - usage
    - spend
  optional:
  - role: unit_id
    hints:
    - customer_id
    - patient_id
    - machine_id
  - role: timestamp
    hints:
    - month
    - date
    - period
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: structure
  uses: sql:structure
  params:
    questions:
    - id_repeats
    - time_present
    - class_shares
  lane: online
  query: |
    SELECT count(*) AS rows,
           count(DISTINCT {unit_id}) AS units,
           count(*) * 1.0 / count(DISTINCT {unit_id}) AS rows_per_unit,
           count(DISTINCT {timestamp}) AS periods,
           avg(CAST({outcome} AS DOUBLE)) AS positive_share
    FROM t
  after:
  - profile
- id: stratified
  uses: primitive:sklearn.model_selection.StratifiedKFold
  params:
    n_splits: 5
    shuffle: true
  lane: online
  after:
  - structure
- id: grouped
  uses: primitive:sklearn.model_selection.GroupKFold
  params:
    n_splits: 5
  lane: online
  after:
  - stratified
- id: temporal
  uses: primitive:sklearn.model_selection.TimeSeriesSplit
  params:
    n_splits: 5
  lane: online
  after:
  - grouped
- id: scores
  uses: primitive:sklearn.model_selection.cross_val_score
  params:
    scoring: roc_auc
  lane: online
  after:
  - temporal
checks:
- id: grouped_cv
  guard: When any id appears in more than one row, folds are grouped by that id; the random-fold score is shown
    only as the optimism it would have claimed. Every scheme reports the per-fold scores, their mean and standard
    deviation; a difference inside one deviation is called noise. Hyperparameters are chosen inside the training
    folds; the outer test fold is scored once. Any model comparison uses identical fold assignments.
- id: temporal_holdout
  guard: When a time column exists, the recommended scheme is forward-chaining (train on earlier, test on later)
    and the gap to shuffled folds is reported.
- id: class_balance
  guard: Folds are stratified on the target whenever a class is under 20% so each fold holds positives.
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
  generator: avaloka.skills.datasets.validation_design:dataset
  seed: 20261129
  planted_truth:
  - id: recommended
    kind: label
    description: planted recommended = "grouped"
  - id: min_optimism_gap
    kind: value
    description: planted min_optimism_gap = 0.05
questions:
- Is the 0.91 AUC real, or did the model see the same customers in train and test?
- How should we validate a model that will score next quarter's accounts?
- Why does the grouped score drop so much?
references:
- cross-validation
- temporal splits
- train-test contamination
---
## Use when

Before trusting any cross-validated score, and whenever the data has repeated
entities or a time axis: monthly customer snapshots, several visits per patient,
sensor readings per machine. The deep `churn` and `fraud` skills call this before
training; `model_family_comparison` relies on its fold assignments.

## Clarify first

- Whether rows are one per entity or repeated (which column is the entity).
- Whether predictions will be made for future periods (then the split is temporal).
- The target's class shares.

## Method

1. Profile; detect repeated ids, a time column, class shares.
2. Score one reference model under stratified, grouped and (if time) forward-chaining folds.
3. Recommend the scheme the structure demands; report the others as the optimism they
   would have shown.

## Statistical guards

See `checks`: grouped when ids repeat; temporal when time exists; fold scores with
spread; no tuning on the test fold; stratify small classes; identical folds for every
model compared.

## Report

Headline: "Rows repeat per <id>, so folds must be grouped: AUC <g> ± <s> grouped
against <r> under random folds, an optimism of <gap>." The scheme table, the per-fold
chart and caveats.
