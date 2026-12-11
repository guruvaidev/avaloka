---
name: regression-with-baseline
version: '1.0'
status: ready
description: Predict a numeric outcome and report the model against the median baseline it must beat, with MAE and
  RMSE on held-out rows and a residual check.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 26
- 8
roles:
  required:
  - role: outcome
    hints:
    - revenue
    - units
    - duration
    - price
    - cost
    - demand
  - role: measure
    hints:
    - price_index
    - discount
    - promo_depth
    - footfall
    - temperature
  optional:
  - role: dimension
    hints:
    - region
    - segment
    - category
  - role: timestamp
    hints:
    - date
    - week
    - month
  - role: unit_id
    hints:
    - store_id
    - sku
    - customer_id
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
  uses: primitive:sklearn.dummy.DummyRegressor
  params:
    strategy: median
  lane: online
  after:
  - leakage
- id: train
  uses: primitive:avaloka.modeling.train_candidates
  params:
    task: regression
    metric: mae
    test_size: 0.25
  lane: online
  after:
  - baseline
- id: mae
  uses: primitive:sklearn.metrics.mean_absolute_error
  lane: online
  after:
  - train
checks:
- id: baseline_to_beat
  guard: The median-of-training baseline is scored on the holdout before any model and shown beside it.
- id: leakage_safe_split
  guard: Near-perfect correlates of the target are quarantined before training and the drop is disclosed.
- id: backtest_horizon
  guard: MAE and RMSE are both reported; a large RMSE/MAE ratio is flagged as a few large misses.
- id: grouped_cv
  guard: Every error figure is computed on a holdout of at least 25% or 200 rows (temporal when a time column exists).
- id: normality_at_scale
  guard: The correlation of residuals with fitted values is reported; above 0.2 the model is called mis-specified
    and the pattern described.
- id: unit_consistency
  guard: Errors are reported in the target's unit and currency, never as bare numbers.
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
  generator: avaloka.skills.datasets.regression_with_baseline:dataset
  seed: 20261129
  planted_truth:
  - id: max_mae_ratio
    kind: value
    description: planted max_mae_ratio = 0.6
  - id: r2_min
    kind: value
    description: planted r2_min = 0.7
  - id: r2_max
    kind: value
    description: planted r2_max = 1.0
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- How well can we predict weekly units from price and promotion depth?
- What is the expected repair cost for each open claim?
- How much better than guessing the median is a model here?
references:
- supervised regression
- baselines
- bias-variance
---
## Use when

The question is "how much?" for rows the data has not seen yet: units next week by
store, repair cost per claim, delivery minutes per order. Not for explaining drivers
with coefficients (use `ols_diagnostics`), not for a single series over time (use
`forecast_with_intervals`), not for the demand pipeline (`demand_forecast`).

## Clarify first

- Which numeric column is the outcome and its unit.
- Whether a time column exists (the holdout then has to be the latest period).
- Whether a feature is known at prediction time; one that is not is leakage.

## Method

1. `recipe:profile`; leakage audit; quarantine.
2. 75/25 holdout (temporal if a time column exists).
3. The baseline: the training median, scored on the holdout.
4. The candidate panel (regularised linear, forest, boosting) by cross-validated MAE.
5. Holdout MAE, RMSE, R²; residuals against fitted values.

## Statistical guards

See `checks`: median baseline first, leakage first, MAE and RMSE, holdout only,
residual pattern reported, units on every error.

## Report

Headline: "<model> predicts <target> within <mae> <unit> on average (baseline <mae0>),
R² <r2> on <n> held-out rows." Then the table, the residual chart, caveats.
