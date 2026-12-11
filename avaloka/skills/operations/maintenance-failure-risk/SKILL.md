---
name: maintenance-failure-risk
version: '1.0'
status: ready
description: Score machines by their risk of failing within a horizon from sensor and maintenance history, judged
  against a no-skill baseline on a time-ordered split, with a Kaplan-Meier survival curve for the fleet.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 48
roles:
  required:
  - role: unit_id
    hints:
    - machine_id
    - asset_id
    - equipment
    - unit
  - role: outcome
    hints:
    - failed
    - failure_30d
    - breakdown
    - fault
  - role: timestamp
    hints:
    - snapshot_date
    - date
    - reading_time
  - role: measure
    hints:
    - vibration
    - temperature
    - age_days
    - hours_run
    - pressure
  optional:
  - role: dimension
    hints:
    - machine_type
    - site
    - line
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: leakage
  uses: primitive:avaloka.stats.detect_target_leakage
  lane: online
  after:
  - profile
- id: split
  uses: primitive:sklearn.model_selection.TimeSeriesSplit
  params:
    holdout: last_window
  lane: online
  after:
  - leakage
- id: baseline
  uses: primitive:sklearn.dummy.DummyClassifier
  params:
    strategy: prior
  lane: online
  after:
  - split
- id: model
  uses: primitive:avaloka.modeling.train_candidates
  params:
    algorithm: random_forest
    task: classification
    compare:
    - gradient_boosting
    - linear
  lane: online
  after:
  - baseline
- id: score
  uses: primitive:sklearn.metrics.roc_auc_score
  params:
    also: precision_at_top_k
  lane: online
  after:
  - model
- id: survival
  uses: sql:survival
  params:
    estimator: kaplan_meier
    horizon_days: 30
  lane: online
  query: |
    -- failure_date is the machine's failure timestamp (NULL while it runs); a machine with none is censored at
    -- its first snapshot plus the observation horizon ($horizon_days), never counted as a survivor beyond it
    WITH per_machine AS (
      SELECT {unit_id} AS machine_id, min({timestamp}) AS first_seen, min(failure_date) AS failed_at
      FROM t GROUP BY 1
    ),
    life AS (
      SELECT machine_id,
             CASE WHEN failed_at IS NOT NULL THEN date_diff('day', first_seen, failed_at) ELSE $horizon_days END AS days,
             failed_at IS NOT NULL AS event
      FROM per_machine
    ),
    risk AS (
      SELECT days, count(*) FILTER (WHERE event) AS d,
             (SELECT count(*) FROM life l2 WHERE l2.days >= l.days) AS at_risk
      FROM life l GROUP BY days
    )
    SELECT days, d, at_risk,
           exp(sum(ln(1 - d * 1.0 / at_risk)) OVER (ORDER BY days)) AS survival
    FROM risk
    WHERE days <= 30
    ORDER BY days
  after:
  - score
checks:
- id: temporal_holdout
  guard: Training rows all precede test rows in time; a random split is never used because a machine's own later
    readings would leak its fate.
- id: baseline_to_beat
  guard: The prior-rate baseline's AUC (0.5) and its precision at top-k are printed beside the model's; a model
    that does not beat them is reported as not useful.
- id: leakage_safe_split
  guard: Columns recorded after the failure (repair cost, downtime, work-order status) are flagged by the leakage
    check and excluded before training.
- id: right_censoring
  guard: Machines still running at the end of the window are censored, not treated as survivors forever, in the
    Kaplan-Meier estimate.
- id: class_balance
  guard: Precision at the top k (k = the planning team's weekly capacity) is the operational metric; AUC alone is
    not the headline.
- id: scope_limit_stated
  guard: A hazard model with covariates (Cox) is not shipped; the report says the survival curve is descriptive
    and the risk ranking comes from the classifier.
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
  generator: avaloka.skills.datasets.maintenance_failure_risk:dataset
  seed: 20261129
  planted_truth:
  - id: baseline_auc
    kind: value
    description: planted baseline_auc = 0.5
  - id: min_model_auc
    kind: value
    description: planted min_model_auc = 0.75
  - id: km_survival_30d
    kind: value
    description: planted km_survival_30d = 0.81
  - id: km_tolerance
    kind: value
    description: planted km_tolerance = 0.05
  public:
  - name: UCI AI4I 2020 Predictive Maintenance
    url: https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset
    spdx: CC-BY-4.0
    attribution: AI4I 2020 Predictive Maintenance Dataset (2020). UCI Machine Learning Repository. doi:10.24432/C5HS5C
questions:
- Which machines should we service this week?
- How much better than guessing is a failure model on our maintenance logs?
- What share of the fleet survives 30 days without a fault?
references:
- predictive maintenance
- survival
- baselines
- temporal splits
- target leakage
---
## Use when

Per-asset readings and a failure history, and the question is which assets to
service first: "Which machines are most likely to fail this month?". Not for
flagging odd readings (`sensor_stream_anomalies`, or the `anomaly_iforest` deep skill),
not for a general classifier write-up (`classification_with_baseline`), not for
control limits (`spc_control_charts`).

## Clarify first

- The horizon ("fail within 30 days") and the snapshot grain.
- Which columns are known at prediction time; anything written after a failure is out.
- The planning capacity k (how many machines can be inspected per week).

## Method

1. `recipe:profile`; leakage check on every candidate feature.
2. Time-ordered split: the last window of snapshots is the test set.
3. Prior-rate baseline; a tree-ensemble classifier via the training lane (random forest by
   default, boosting and a linear model compared when time allows).
4. AUC and precision at top-k for both, on the test window.
5. Kaplan-Meier survival from each machine's first snapshot to failure or censoring,
   read at the horizon.

## Statistical guards

See `checks`: temporal split; baseline beside the model; leakage audit; censoring;
top-k as the operational metric; Cox named as planned.

## Report

Headline: "The model ranks <k> machines for inspection with precision <p> against the
baseline's <p0> (AUC <auc> vs 0.5); fleet 30-day survival is <s>." Then the comparison
table, the top-k list, the survival curve and caveats.
