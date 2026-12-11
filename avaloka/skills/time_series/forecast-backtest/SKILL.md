---
name: forecast-backtest
version: '1.0'
status: ready
description: Compare forecasting methods on rolling origins over the series' own history, with a seasonal-naive
  baseline and a scale-free error, so the method chosen is the one that would have worked.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 41
roles:
  required:
  - role: measure
    hints:
    - units
    - revenue
    - signups
    - orders
  - role: timestamp
    hints:
    - month
    - week
    - date
  optional:
  - role: dimension
    hints:
    - region
    - product
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: origins
  uses: primitive:sklearn.model_selection.TimeSeriesSplit
  params:
    n_splits: 8
    test_size: horizon
  lane: online
  after:
  - profile
- id: naive
  uses: sql:naive
  params:
    baseline: seasonal_naive
  lane: online
  query: "SELECT {timestamp} AS period, {measure} AS actual,\n       lag({measure}, 12) OVER (ORDER BY {timestamp})\
    \ AS seasonal_naive\nFROM t ORDER BY period\n"
  after:
  - origins
- id: ets
  uses: primitive:statsmodels.tsa.holtwinters.ExponentialSmoothing
  params:
    trend: add
    seasonal: add
  lane: online
  after:
  - naive
- id: arima
  uses: primitive:statsmodels.tsa.arima.ARIMA
  params:
    order: auto_small_grid
  lane: online
  after:
  - ets
- id: errors
  uses: primitive:sklearn.metrics.mean_absolute_error
  params:
    also: mase
  lane: online
  after:
  - arima
checks:
- id: min_periods
  guard: At least five rolling origins; fewer and the comparison is reported as indicative only.
- id: backtest_horizon
  guard: MASE (MAE over the in-sample seasonal-naive MAE) is reported beside MAE so folds and series are comparable.
    The winner is the method with the lower median MASE across folds, not the lower mean, so one bad fold does not
    decide. Every fold's error for every method is in the report; a single summary number is not enough.
- id: as_of_date
  guard: Each origin fits only on rows before it; the test window is never used to choose hyperparameters or seasonal
    period.
- id: baseline_to_beat
  guard: Seasonal-naive is scored as a method; when it wins, the report says to use it and why.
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
  generator: avaloka.skills.datasets.forecast_backtest:dataset
  seed: 20261129
  planted_truth:
  - id: winner
    kind: label
    description: planted winner = "seasonal_naive"
  - id: ets_loses_at_least
    kind: value
    description: planted ets_loses_at_least = 6
  - id: origins
    kind: value
    description: planted origins = 8
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Would copying last year have beaten our forecast?
- Which method should we forecast monthly units with?
- How does the forecast error change with horizon?
references:
- rolling-origin evaluation
- forecast accuracy
- baselines
- temporal splits
---
## Use when

Choosing or defending a forecasting method: "Should we keep the Holt-Winters
forecast or just use last year?", "How wrong has our method been, period by
period?". Run it before `forecast_with_intervals` picks a model for a series that
matters. Not for the forecast itself.

## Clarify first

- The horizon per origin (12 months, 4 weeks).
- Which methods are in scope; seasonal-naive is always included.
- Whether the series has known breaks that should start the evaluation later.

## Method

1. Rolling origins with `TimeSeriesSplit` (8 splits, test size = horizon).
2. At each origin: seasonal-naive, additive Holt-Winters, and a small ARIMA grid,
   fitted on rows before the origin only.
3. MAE and MASE per fold per method.
4. Winner by median MASE; margin and fold-wise win counts.

## Statistical guards

See `checks`: five origins minimum; MASE; median decides; no future rows; naive is a
contender; the fold table is shown.

## Report

Headline: "Over <k> origins, <method> had the lowest median MASE (<v>), beating
seasonal-naive in <w> of <k> folds." Fold table, error-by-origin chart, margin figure,
caveats (series length, breaks).
