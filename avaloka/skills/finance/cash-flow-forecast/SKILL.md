---
name: cash-flow-forecast
version: '1.0'
status: ready
description: Forecast net cash by month with a seasonal model and prediction intervals from backtest residuals,
  adding committed items (payroll, scheduled receipts) deterministically instead of forecasting them.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 41
- 60
roles:
  required:
  - role: timestamp
    hints:
    - month
    - period
    - date
  - role: measure
    hints:
    - net_cash
    - operating_cash
    - cash_in
    - cash_out
    - net_flow
    - payroll
    - committed
    - scheduled_receipts
    - rent
    many: true
  optional:
  - role: dimension
    hints:
    - entity
    - currency
    - account
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: trend
  uses: recipe:trend
  params:
    grain: month
  lane: online
  after:
  - profile
- id: split_committed
  uses: sql:split_committed
  params:
    rule: committed items are separated from the series to forecast
  lane: online
  query: |
    -- operating_cash is the column bound to {measure}; payroll is the committed line (measure, many)
    SELECT date_trunc('month', {timestamp}) AS month,
           sum({measure}) + sum(payroll) AS net_cash,
           sum(payroll) AS committed,
           sum({measure}) AS to_forecast
    FROM t
    GROUP BY 1
    ORDER BY 1
  after:
  - trend
- id: baseline
  uses: sql:baseline
  params:
    model: seasonal_naive
    horizon: 6
  lane: online
  query: |
    WITH m AS (
      SELECT date_trunc('month', {timestamp}) AS month, sum({measure}) AS to_forecast FROM t GROUP BY 1
    )
    SELECT month, to_forecast,
           lag(to_forecast, 12) OVER (ORDER BY month) AS seasonal_naive,
           abs(to_forecast - lag(to_forecast, 12) OVER (ORDER BY month)) AS naive_abs_error
    FROM m
    ORDER BY month
  after:
  - split_committed
- id: backtest
  uses: primitive:statsmodels.tsa.holtwinters.ExponentialSmoothing
  params:
    trend: add
    seasonal: add
    period: 12
    rolling_origins: 6
  lane: online
  after:
  - baseline
- id: forecast
  uses: primitive:statsmodels.tsa.holtwinters.ExponentialSmoothing
  params:
    model: ets_additive
    horizon: 6
    interval: 0.8
  lane: online
  after:
  - backtest
- id: add_committed
  uses: sql:add_committed
  params:
    rule: forecast plus committed items per month
  lane: online
  query: |
    -- the committed line is known for every future month, so it is carried forward, never forecast;
    -- the forecast_model step adds its model_part to this committed schedule to give forecast_total
    WITH last AS (SELECT max(date_trunc('month', {timestamp})) AS m FROM t),
         committed AS (SELECT payroll FROM t WHERE date_trunc('month', {timestamp}) = (SELECT m FROM last))
    SELECT last.m + to_months(h) AS month, committed.payroll AS committed
    FROM last, committed, (SELECT unnest(generate_series(1, $horizon)) AS h)
    ORDER BY month
  after:
  - forecast
checks:
- id: scope_limit_stated
  guard: Items with a known date and amount (payroll, rent, scheduled receipts) are removed before fitting and added
    back exactly; the report shows the two parts separately.
- id: min_periods
  guard: A seasonal model needs at least 24 months of history and a backtest interval needs 36 (24 to fit plus 12
    origins); with 12 to 23 months a non-seasonal model is used and seasonality is reported as unassessed; under
    12 months only the naive baseline is shown.
- id: baseline_to_beat
  guard: The seasonal-naive forecast and its backtest error are reported beside the model's; a model that does not
    beat it is not the headline.
- id: interval_coverage_backtested
  guard: The 80 percent interval is built from rolling-origin backtest residuals at each horizon, not from in-sample
    residuals, and its backtest coverage is printed.
- id: incomplete_period_excluded
  guard: The current month is excluded from the history unless its last posting is on the month's last day.
- id: unit_consistency
  guard: A multi-currency series is forecast per currency or converted at a stated rate; it is never summed raw.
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
  generator: avaloka.skills.datasets.cash_flow_forecast:dataset
  seed: 20261129
  planted_truth:
  - id: payroll_per_month
    kind: value
    description: planted payroll_per_month = -120.0
  - id: seasonal_period
    kind: value
    description: planted seasonal_period = 12
  - id: holdout_months
    kind: value
    description: planted holdout_months = 6
questions:
- Forecast our monthly net cash for the next six months with a range.
- How much of next quarter's outflow is already committed?
- Does the forecast beat just repeating last year's months?
references:
- cash forecasting
- seasonality
- exponential smoothing
- prediction intervals
- forecast accuracy
---
## Use when

A finance team wants next quarter's or half-year's cash position as a range: "What
will net cash look like over the next six months?", "When does the runway get tight?".
Not for a single-series trend without a forecast (use `trend_decomposition`), not for
demand or sales volumes (use `forecast_with_intervals` or the `demand_forecast` deep skill).

## Clarify first

- Which items are committed (payroll dates, rent, debt service, signed receipts) and their amounts.
- The horizon, and whether the current month is complete.
- The currency, when more than one entity is present.

## Method

1. `recipe:profile` and `recipe:trend` at month grain for the shape of the series.
2. Separate committed items; the remainder is the series to forecast.
3. Seasonal-naive baseline over the horizon, with its backtest error.
4. Additive Holt-Winters (trend and 12-month seasonality) fitted with rolling origins;
   the residuals at each horizon give the 80 percent interval.
5. Forecast the horizon; add committed items back per month; report both parts.

## Statistical guards

History length decides the model class; the baseline is always shown; intervals come
from out-of-sample residuals; committed items are facts, not forecasts; incomplete
months and mixed currencies are excluded before fitting.

## Report

Headline: "Net cash over the next <h> months is expected between <low> and <high>
(80 percent), including <committed> of committed items; the model's backtest error is
<MAPE> against the seasonal-naive <MAPE>." The line chart with the interval, the
monthly table, backtest errors, committed items, and caveats.
