---
name: conformal-intervals
version: '1.0'
status: ready
description: Put an honest interval around any model's point predictions by calibrating residuals on rows the model
  did not train on, with the achieved coverage measured rather than assumed.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 41
roles:
  required:
  - role: outcome
    hints:
    - signups
    - revenue
    - units
    - duration
  - role: measure
    hints:
    - spend
    - price
    - footfall
    - temperature
  optional:
  - role: timestamp
    hints:
    - date
    - month
  - role: unit_id
    hints:
    - store_id
    - campaign_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: split
  uses: sql:split
  params:
    train: 0.5
    calibration: 0.25
    test: 0.25
    temporal_when_time: true
  lane: online
  query: "-- a deterministic pseudo-random order: the split is by row, not by time\nWITH ranked AS (\n  SELECT *,\
    \ percent_rank() OVER (ORDER BY hash(CAST({measure} AS VARCHAR) || '|' || CAST({outcome} AS VARCHAR))) AS pos\
    \ FROM t)\nSELECT *, CASE WHEN pos < $train THEN 'train'\n               WHEN pos < $train + $calibration THEN\
    \ 'calibration'\n               ELSE 'test' END AS split\nFROM ranked\n"
  after:
  - profile
- id: fit
  uses: primitive:sklearn.ensemble.HistGradientBoostingRegressor
  lane: online
  after:
  - split
- id: calibrate
  uses: primitive:avaloka.uncertainty.split_conformal_regression
  params:
    target_coverage: 0.9
  lane: online
  after:
  - fit
- id: classify_variant
  uses: primitive:avaloka.uncertainty.split_conformal_classification
  params:
    when: classification
  lane: online
  after:
  - calibrate
checks:
- id: leakage_safe_split
  guard: The calibration rows are disjoint from the training rows and from the test rows; residuals from training
    rows are never used.
- id: declared_before_running
  guard: The target coverage (default 90%) is in the headline with the empirical coverage measured on the test rows
    beside it.
- id: min_rows
  guard: At least 100 calibration rows; fewer makes the quantile too coarse and the skill refuses with the count.
- id: scope_limit_stated
  guard: Coverage is marginal and assumes the scored rows are exchangeable with the calibration rows; a temporal
    split is used when time exists and the caveat is printed. Split conformal gives one half-width for every row;
    the report says so and does not present it as a per-row uncertainty.
- id: interval_coverage_backtested
  guard: An empirical coverage outside ±4 points of the target is reported as a miss, not rounded to the target.
outputs:
- metric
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
  generator: avaloka.skills.datasets.conformal_intervals:dataset
  seed: 20261129
  planted_truth:
  - id: target_coverage
    kind: value
    description: planted target_coverage = 0.9
  - id: coverage_min
    kind: value
    description: planted coverage_min = 0.86
  - id: coverage_max
    kind: value
    description: planted coverage_max = 0.94
  - id: min_calibration_n
    kind: value
    description: planted min_calibration_n = 100
questions:
- Give me next month's signups as a range, not a number.
- How wide does the interval have to be to be right 9 times in 10?
- Does the model's uncertainty hold up on data it has not seen?
references:
- conformal prediction
- prediction intervals
- cross-validation
---
## Use when

A point prediction is not enough: "next month's signups as a range we can plan
around", "how sure is the model on each quote?". Wraps any regressor or classifier
from `regression_with_baseline`, `classification_with_baseline` or a deep skill.
For a time series alone use `forecast_with_intervals`.

## Clarify first

- The coverage the plan needs (90% by default; 80% or 95% on request).
- Whether predictions are for a future period (then the split is temporal).
- Regression or classification (the classification variant gives prediction sets).

## Method

1. Profile; 50/25/25 train/calibration/test split (temporal when time exists).
2. Fit the model on the training rows.
3. `avaloka.uncertainty.split_conformal_regression`: the residual quantile from the
   calibration rows at the target coverage; intervals for the test rows.
4. Empirical coverage and mean width on the test rows.

## Statistical guards

See `checks`: disjoint calibration; target and achieved coverage together; at least
100 calibration rows; the exchangeability caveat; constant width disclosed; misses
reported as misses.

## Report

Headline: "90% intervals of ± <w> <unit> cover <c>% of <n> unseen rows." The coverage
figure, the intervals-against-actuals chart and caveats.
