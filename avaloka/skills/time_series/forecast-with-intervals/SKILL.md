---
name: forecast-with-intervals
version: '1.0'
status: ready
description: Forecast a single series a few periods ahead as a range with stated coverage, checked against a seasonal-naive
  baseline and calibrated from backtest residuals rather than from the model's own formula.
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
    - signups
    - revenue
    - orders
    - units
    - cash
  - role: timestamp
    hints:
    - date
    - month
    - week
  optional:
  - role: dimension
    hints:
    - region
    - product_line
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: trend
  uses: recipe:trend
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
  - trend
- id: ets
  uses: primitive:statsmodels.tsa.holtwinters.ExponentialSmoothing
  params:
    family: holt_winters
    trend: add
    seasonal: add
    initialization_method: heuristic
    smoothing_level: 0.2
    smoothing_trend: 0.05
    smoothing_seasonal: 0.1
    optimized: false
  lane: online
  after:
  - naive
- id: ets_fit
  uses: primitive:statsmodels.tsa.holtwinters.ExponentialSmoothing
  lane: online
  after:
  - ets
- id: arima_alt
  uses: primitive:statsmodels.tsa.arima.ARIMA
  params:
    when: ets_fails_or_no_season
  lane: online
  after:
  - ets_fit
- id: backtest
  uses: primitive:sklearn.model_selection.TimeSeriesSplit
  params:
    one_step: true
    last_n: 12
  lane: online
  after:
  - arima_alt
- id: interval
  uses: primitive:avaloka.uncertainty.split_conformal_regression
  params:
    target_coverage: 0.9
  lane: online
  after:
  - backtest
checks:
- id: baseline_to_beat
  guard: A seasonal-naive (or last-value, when no season) forecast is computed on the same holdout and its error
    is reported; a model that does not beat it is not the headline.
- id: interval_coverage_backtested
  guard: The interval is a split-conformal interval from one-step backtest residuals on the training tail; a model-theoretic
    interval is shown only as a secondary line. Every range names its target coverage and, when a holdout exists,
    its empirical coverage on that holdout.
- id: seasonality_detected
  guard: A seasonal model needs at least three full cycles of training data; with fewer, the seasonal term is dropped
    and the report says so.
- id: backtest_horizon
  guard: The horizon is at most one third of the history; a longer request is answered to that bound with the reason.
    The model is chosen on a holdout of at least the horizon length that the model never saw; the headline error
    is the holdout error.
outputs:
- metric
- chart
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
  generator: avaloka.skills.datasets.forecast_with_intervals:dataset
  seed: 20261129
  planted_truth:
  - id: holdout_mape_below
    kind: value
    description: planted holdout_mape_below = 0.06
  - id: coverage_at_least
    kind: value
    description: planted coverage_at_least = 0.8
  - id: beats_seasonal_naive
    kind: label
    description: planted beats_seasonal_naive = true
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Give me a range for next month's signups I can plan hiring around.
- What does cash collected look like over the next three months?
- Will orders beat last December?
references:
- exponential smoothing
- ARIMA
- prediction intervals
- conformal prediction
- baselines
---
## Use when

One series, a few periods ahead, and a range the team can plan around: "What
will signups be next month?", "Cash in over the next quarter?". Not for thousands
of SKUs with hierarchy and promotions (the deep `demand_forecast` skill), not for
sparse zero-heavy series (`intermittent_demand`), not for comparing forecast
methods at length (`forecast_backtest`).

## Clarify first

- The horizon and grain, if the question gives neither.
- Whether the measure is a flow (sum per period) or a stock (last value per period).
- Known future events (price change, launch) the series cannot know about.

## Method

1. Regular series via `recipe:trend`; gaps and the incomplete last period handled first.
2. Seasonal-naive baseline on a holdout of the horizon length.
3. Additive Holt-Winters when three cycles exist, with heuristic initial states and
   fixed smoothing weights (level 0.2, trend 0.05, season 0.1); nothing is optimised,
   so the same data gives the same forecast on every platform. ARIMA when there is no
   season or the Holt-Winters forecast is not finite.
4. One-step backtest over the last twelve training points; split-conformal interval
   at 90% from those residuals around the point forecast.
5. Holdout MAPE for model and baseline; empirical coverage on the holdout.

## Statistical guards

See `checks`: the baseline is always there; intervals come from residuals; three
cycles before a seasonal term; horizon capped; coverage stated; model chosen on a
holdout it never saw.

## Report

Headline: "<measure> for <next period> is expected between <lo> and <hi> (90%);
point <p>; holdout error <mape> against seasonal-naive <naive>." Forecast chart with
band, holdout error table, coverage figure, caveats.
