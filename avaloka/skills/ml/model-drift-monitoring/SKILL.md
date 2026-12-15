---
name: model-drift-monitoring
version: '1.0'
status: ready
description: Compare the features (and labels, when present) a deployed model sees now with the data it was trained
  on, flagging distribution drift by PSI with a statistical test as corroboration, not as the decision.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 84
roles:
  required:
  - role: measure
    hints:
    - score
    - amount
    - tenure
    - usage
    - feature
  - role: dimension
    hints:
    - period
    - snapshot
    - batch
    - month
  optional:
  - role: timestamp
    hints:
    - scored_at
    - date
  - role: outcome
    hints:
    - label
    - outcome
    - actual
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: reference_bins
  uses: primitive:numpy.percentile
  params:
    deciles_from: reference
  lane: online
  after:
  - profile
- id: psi
  uses: sql:psi
  params:
    per_feature: sum((q-p)*ln(q/p)) over the reference deciles
  lane: sampled_online
  query: "-- decile edges fixed on the reference period; the current period is binned on those edges\nWITH edges\
    \ AS (\n  SELECT unnest(quantile_cont({measure}, [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9])) AS e\n  FROM\
    \ t WHERE {dimension} = 'reference'),\nbinned AS (\n  SELECT {dimension} AS period,\n         (SELECT count(*)\
    \ FROM edges WHERE edges.e < t.{measure}) AS bin\n  FROM t),\nshare AS (\n  SELECT period, bin, greatest(count(*)\
    \ * 1.0 / sum(count(*)) OVER (PARTITION BY period), 1e-4) AS p\n  FROM binned GROUP BY 1, 2)\nSELECT sum((c.p\
    \ - r.p) * ln(c.p / r.p)) AS psi\nFROM share r JOIN share c USING (bin)\nWHERE r.period = 'reference' AND c.period\
    \ = 'current'\n"
  after:
  - reference_bins
- id: ks
  uses: primitive:scipy.stats.ks_2samp
  lane: online
  after:
  - psi
- id: label_drift
  uses: primitive:statsmodels.stats.proportion.proportions_ztest
  params:
    when: labels_present
  lane: online
  after:
  - ks
checks:
- id: declared_before_running
  guard: PSI bins are the reference period's deciles; the current period is never re-binned on itself.
- id: effect_size_reported
  guard: A feature is flagged when PSI > 0.2, or when KS p < 0.01 and PSI > 0.1; a small p-value at large n with
    PSI under 0.1 is reported as "statistically detectable, practically small".
- id: min_rows
  guard: Both periods have at least 500 rows, else PSI is reported with a small_n caveat and no flag is raised on
    it alone.
- id: class_balance
  guard: When labels exist, the positive rate is compared separately from the features; feature drift without label
    drift is said to be that.
- id: out_of_time_validation
  guard: The model's own output distribution is one of the monitored columns when it is present.
- id: scope_limit_stated
  guard: The report recommends review, never says the model is wrong; performance can only be judged with labels.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - online
  - sampled_online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.model_drift_monitoring:dataset
  seed: 20261129
  planted_truth:
  - id: drifted
    kind: set
    description: planted drifted = ["f2", "f5"]
  - id: psi_threshold
    kind: value
    description: planted psi_threshold = 0.2
questions:
- Has the input data to the churn model changed since we deployed it?
- Which features moved the most this month, and by how much?
- 'The alert fired on ''tenure'': is that drift or just a big sample?'
references:
- distribution drift
- PSI
- model selection
---
## Use when

A model has been serving for a while and the question is "is the data it sees still
the data it learned from?". Pairs with the deploy/watch/predict panel. Not for finding
anomalous rows (use `univariate_outliers` or the deep `anomaly_iforest`).

## Clarify first

- Which snapshot is the reference (training data or the first scoring month).
- Whether labels have arrived for the current period.
- The model's score column, if it is in the table.

## Method

1. Profile both periods.
2. Decile edges from the reference per feature; PSI of current against them.
3. Two-sample KS as corroboration.
4. Label rate comparison when labels exist; score distribution as a feature.

## Statistical guards

See `checks`: bins from the reference; effect size decides, the p-value corroborates;
both periods sized; label drift separate; score drift included; no claim about model
quality without labels.

## Report

Headline: "<k> of <n> features drifted since <reference>: <names> (PSI <values>);
the rest are stable (PSI < 0.1)." Then the PSI table, the paired histograms and caveats.
