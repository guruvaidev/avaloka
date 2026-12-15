---
name: leakage-audit
version: '1.0'
status: ready
description: Find columns that encode the outcome before a model is trained — post-outcome statuses, near-copies
  of the label, future-dated fields — quarantine them and disclose the drop.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 10
- 88
roles:
  required:
  - role: outcome
    hints:
    - default
    - churned
    - fraud
    - approved
    - outcome
  optional:
  - role: measure
    hints:
    - income
    - balance
    - utilization
    - tenure
  - role: dimension
    hints:
    - status
    - stage
    - result
    - segment
  - role: timestamp
    hints:
    - application_date
    - event_time
    - updated_at
  - role: unit_id
    hints:
    - customer_id
    - account_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: detector
  uses: primitive:avaloka.stats.detect_target_leakage
  lane: online
  after:
  - profile
- id: single_feature_auc
  uses: primitive:sklearn.metrics.roc_auc_score
  params:
    limit: 0.95
  lane: online
  after:
  - detector
- id: purity_by_candidate
  uses: sql:purity_by_candidate
  params:
    rule: feature timestamp <= outcome timestamp for every row
  lane: online
  query: "-- target purity within each value of a candidate column: a leak is nearly pure everywhere\n-- (t.{outcome}:\
    \ the target column is qualified because a target may be named by a SQL keyword)\nSELECT t.{dimension} AS candidate_value,\
    \ count(*) AS n,\n       greatest(avg(CAST(t.{outcome} AS DOUBLE)), 1 - avg(CAST(t.{outcome} AS DOUBLE))) AS\
    \ purity\nFROM t GROUP BY 1 ORDER BY 1\n"
  after:
  - single_feature_auc
- id: correlated_pairs
  uses: primitive:avaloka.stats.correlation_pairs
  lane: online
  after:
  - purity_by_candidate
checks:
- id: leakage_safe_split
  guard: Avaloka's own detector (near-perfect correlation, deterministic mapping) runs on every candidate feature
    before any model. A numeric feature whose one-column AUC against the target exceeds 0.95 is quarantined even
    when its correlation is under the detector's 0.98 rule. A column whose name says after/post/outcome/status/result/final
    is quarantined for review even when its statistics look ordinary. When feature and outcome timestamps exist,
    any feature recorded after the outcome is quarantined and the share of such rows is reported. Identifier-like
    columns (unique share ≥ 0.5) are not scored as leaks; they are dropped as identifiers instead. Any model trained
    afterwards excludes the quarantined columns and the report lists them with the rule that caught each.
outputs:
- metric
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
  generator: avaloka.skills.datasets.leakage_audit:dataset
  seed: 20261129
  planted_truth:
  - id: leaking
    kind: set
    description: planted leaking = ["collections_flag", "status_after_review"]
  - id: clean
    kind: set
    description: planted clean = ["income", "tenure_months", "utilization"]
  public:
  - name: UCI Statlog German Credit
    url: https://archive.ics.uci.edu/dataset/144/statlog+german+credit+data
    spdx: CC-BY-4.0
    attribution: Hofmann, H. (1994). Statlog (German Credit Data). UCI Machine Learning Repository. doi:10.24432/C5NC77
questions:
- Why does this claims model score 99% — is something leaking?
- Which columns in the credit file are filled after the decision?
- Is 'collections_status' safe to use for predicting default?
references:
- target leakage
- train-test contamination
- supervised classification
---
## Use when

Before any model is trained on a labelled table, and whenever a model looks too
good: AUC above 0.95 on first try, or a feature that "predicts" the outcome alone.
Pairs with `classification_with_baseline`, `class_imbalance`, `credit_scorecard`,
`readmission_risk_baseline` and the deep `churn` and `fraud` skills.

## Clarify first

- The outcome column and the moment it becomes known.
- Which columns are filled in after that moment (collections status, review result).
- Whether a timestamp per field exists; if not, name-based rules carry the weight.

## Method

1. Profile for roles and unique shares.
2. `avaloka.stats.detect_target_leakage`: near-perfect correlation and deterministic
   or near-deterministic mapping.
3. Single-feature AUC for every numeric feature; above 0.95 is quarantined.
4. Name tokens (after, post, outcome, status, result, final) quarantine for review.
5. Time ordering when timestamps exist.
6. Correlated pairs so a quarantined column's proxies are visible too.

## Statistical guards

See `checks`: detector first, the AUC rule, the name rule, time ordering, identifiers
excluded, and training only on what remains with the list disclosed.

## Report

Headline: "<k> columns encode the outcome and were quarantined: <names>, caught by
<rules>; <m> features remain." The quarantine table with the rule and the figure
behind each, the clean-feature table, and caveats (name-rule columns awaiting review).
