---
name: class-imbalance
version: '1.0'
status: ready
description: Train and judge a classifier for a rare outcome so that accuracy never hides a useless model, with
  macro-F1, PR-AUC and a threshold chosen on validation rows.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 14
- 86
roles:
  required:
  - role: outcome
    hints:
    - flagged
    - fraud
    - defaulted
    - failed
    - returned
    - rare_event
  - role: measure
    hints:
    - amount
    - velocity
    - distance
    - count
    - score
  optional:
  - role: dimension
    hints:
    - channel
    - merchant_category
    - region
  - role: timestamp
    hints:
    - timestamp
    - date
  - role: unit_id
    hints:
    - transaction_id
    - account_id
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
  uses: primitive:sklearn.ensemble.HistGradientBoostingClassifier
  params:
    class_weight: balanced
  lane: online
  after:
  - baseline
- id: threshold
  uses: primitive:sklearn.metrics.f1_score
  params:
    average: macro
    chosen_on: validation
  lane: online
  after:
  - train
- id: confusion
  uses: primitive:sklearn.metrics.confusion_matrix
  lane: online
  after:
  - threshold
- id: ranking
  uses: primitive:sklearn.metrics.roc_auc_score
  lane: online
  after:
  - confusion
checks:
- id: class_balance
  guard: Accuracy is shown only beside the always-majority baseline's accuracy; the headline metric is macro-F1
    with PR-AUC. The positive share is stated with the PR-AUC so the lift over the prevalence line is visible. Train,
    validation and test are stratified on the target so each holds the same positive share.
- id: grouped_cv
  guard: The decision threshold is chosen on a validation split disjoint from the test split; the test split is
    scored once.
- id: min_group_n
  guard: Fewer than 20 positives in the test split is a small_n caveat and the interval on macro-F1 is bootstrapped.
- id: declared_before_running
  guard: When the cost of a miss versus a false alarm is known the threshold is set by cost, and the report says
    which cost ratio it used.
- id: leakage_safe_split
  guard: The leakage audit runs before training; a near-copy of the rare label is quarantined.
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
  generator: avaloka.skills.datasets.class_imbalance:dataset
  seed: 20261129
  planted_truth:
  - id: prevalence
    kind: value
    description: planted prevalence = 0.02
  - id: baseline_accuracy
    kind: value
    description: planted baseline_accuracy = 0.98
  - id: baseline_macro_f1
    kind: value
    description: planted baseline_macro_f1 = 0.49
  - id: min_tuned_macro_f1
    kind: value
    description: planted min_tuned_macro_f1 = 0.65
  public:
  - name: UCI Default of Credit Card Clients
    url: https://archive.ics.uci.edu/dataset/350/default+of+credit+card+clients
    spdx: CC-BY-4.0
    attribution: Yeh, I-C. (2009). Default of Credit Card Clients. UCI Machine Learning Repository. doi:10.24432/C55S3H
questions:
- '94% accurate and useless: what does the model actually catch?'
- Which shipments are at risk of damage, given 1.5% ever are?
- How many false alarms per true catch at the chosen threshold?
references:
- class imbalance
- macro F1
- supervised classification
- baselines
---
## Use when

The outcome is rare, roughly under 5%: failed parts, returned orders, late payers.
This skill is the generic rare-class method; the `fraud` deep skill owns transaction
fraud end to end and `anomaly_iforest` owns unlabelled outliers.

## Clarify first

- The positive share, and whether the label is complete (undetected positives are
  labelled negative and cap every metric).
- The cost of a miss against a false alarm, if the business knows it.
- Whether rows repeat per entity (then splits are grouped).

## Method

1. Profile; leakage audit; stratified 50/25/25 train/validation/test.
2. The always-majority baseline: accuracy and macro-F1 on the test split.
3. A class-weighted boosted model; the threshold that maximises macro-F1 (or minimises
   cost) on the validation split.
4. Test split scored once: macro-F1, PR-AUC with prevalence, ROC-AUC, the confusion matrix.

## Statistical guards

See `checks`: accuracy is never the headline; prevalence beside PR-AUC; threshold
from validation only; stratified splits; few positives means a bootstrapped interval;
cost ratio stated when used; leakage first.

## Report

Headline: "Positives are <p>% of rows; always-'no' scores <a0> accuracy but macro-F1
<f0>. The model reaches macro-F1 <f> and PR-AUC <ap> at threshold <t>." Then the
confusion matrix, the baseline-vs-model table and caveats.
