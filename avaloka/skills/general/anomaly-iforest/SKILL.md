---
name: anomaly-iforest
version: "1.0"
status: planned
description: Generalised anomaly detection over one or many measures, with isolation forest, robust z and seasonal residual lanes that must agree
domain: general
level: data_science
editions: [oss, free, professional, enterprise]
roles:
  required:
    - {role: amount, hints: [value, metric, reading, measure], many: true}
  optional:
    - {role: timestamp}
    - {role: entity_id, hints: [sensor_id, host, device]}
    - {role: category}
    - {role: label, hints: [is_anomaly, anomaly]}
steps:
  - {id: s1, uses: recipe:profile, lane: univariate}
  - {id: s2, uses: recipe:anomalies, params: {measure: $amount, time: $timestamp}, lane: univariate, after: [s1]}
  - {id: s3, uses: primitive:seasonal_residual, params: {measures: $amount, time: $timestamp, by: $entity_id}, lane: seasonal, after: [s1]}
  - {id: s4, uses: primitive:robust_z, params: {measures: $amount, on: s3}, lane: seasonal, after: [s3]}
  - {id: s5, uses: primitive:isolation_forest, params: {features: $amount, contamination: 0.02, by: $category}, lane: iforest, after: [s1]}
  - {id: s6, uses: primitive:contamination_check, params: {lanes: [s2, s4, s5], bound: 0.05}, lane: univariate, after: [s2, s4, s5]}
checks: [min_rows, duplicates, contamination_bound, outlier_share, period_completeness, baseline_to_beat, multiple_testing_control]
outputs: [table, chart, metric, report_section, notebook]
swarm:
  lanes: [univariate, seasonal, iforest]
  min_lanes: 2
  essential: [univariate, iforest]
  merge: vote
dataset:
  generator: avaloka.skills.datasets.anomalies:generate
  seed: 7
  planted_truth:
    - {id: point_anomalies, kind: set, description: "the 25 injected point outliers at 6 to 9 MAD"}
    - {id: contextual_anomalies, kind: set, description: "the 10 values normal in level but 5 MAD off their seasonal median"}
    - {id: multivariate_anomalies, kind: set, description: "the 15 rows unusual only in the joint distribution of three measures"}
    - {id: level_shift_start, kind: value, description: "the period index where one entity's level shifts, which must not be flagged as a run of outliers"}
  public:
    - {name: "Statlog (Shuttle)", url: "https://archive.ics.uci.edu/dataset/148", spdx: CC-BY-4.0, attribution: "Statlog (Shuttle) [Dataset]. UCI Machine Learning Repository, https://archive.ics.uci.edu/dataset/148"}
questions:
  - "Detect anomalies in these sensor readings"
  - "Which transactions are unusual compared with the rest?"
  - "Find outliers across all the numeric columns at once"
  - "Are there unusual days in the daily totals after accounting for weekly seasonality?"
  - "Run an isolation forest on this data and show me the strangest rows"
references: [Robust statistics and MAD, Isolation forests, Seasonal decomposition, Contextual versus point anomalies, Multiple comparisons]
---
## Use when
The question asks for unusual, abnormal, outlying or anomalous rows, points or periods, without naming a specific domain mechanism. Fraud and ledger questions route to their own skills; this one is the general case.

## Clarify first
Ask which measures to examine only when the question names none and the table has more than eight numeric columns. A time column is used when present and never asked for.

## Method
Three lanes score every row. The univariate lane is the existing anomalies recipe (robust z on each measure, seasonal residual when a time column exists). The seasonal lane removes the seasonal median at one coarser grain per entity and scores the residual. The isolation-forest lane scores the joint distribution of all measures with a declared contamination bound. A row is reported when two lanes agree; rows that only one lane flags are listed separately as "single-method".

## Statistical guards
Fewer than 30 rows refuses. A total flagged share above the bound qualifies the run as a rule problem, not a data finding. With a label present, precision and recall at the flagged count must beat random flagging at the same count. A level shift is reported as a change, not as a run of outliers, by the seasonal lane's test for a persistent shift. Per-measure thresholds are Bonferroni-adjusted when many measures are scanned.

## Report
Headline: rows flagged by two or more methods, share of rows, strongest departure. Tables: voted anomalies with per-lane scores; single-method list; level shifts. Charts: each measure over time with flags; isolation-forest score distribution. Evidence: contamination bound, shares per lane, label-based precision when a label exists.
