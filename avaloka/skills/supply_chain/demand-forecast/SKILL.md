---
name: demand-forecast
version: "1.0"
status: planned
description: Forecast demand per item and location with seasonality, honest backtests and a stockout-aware reading of the history
domain: supply_chain
level: statistics
editions: [oss, free, professional, enterprise]
roles:
  required:
    - {role: timestamp, hints: [week, ship_date]}
    - {role: demand, hints: [quantity, qty_sold, orders]}
  optional:
    - {role: item}
    - {role: location}
    - {role: stock_on_hand}
    - {role: lead_time}
    - {role: supplier}
    - {role: price}
steps:
  - {id: s1, uses: recipe:profile, lane: history}
  - {id: s2, uses: recipe:trend, params: {measure: $demand, time: $timestamp}, lane: history, after: [s1]}
  - {id: s3, uses: primitive:stockout_censoring, params: {demand: $demand, stock: $stock_on_hand}, lane: history, after: [s1]}
  - {id: s4, uses: primitive:naive_seasonal_baseline, params: {measure: $demand, time: $timestamp, by: [$item, $location]}, lane: baseline, after: [s3]}
  - {id: s5, uses: primitive:ets_forecast, params: {measure: $demand, time: $timestamp, by: [$item, $location], horizon: 8}, lane: model, after: [s3]}
  - {id: s6, uses: primitive:backtest, params: {folds: 4, horizon: 8, compare: [s4, s5]}, lane: model, after: [s4, s5]}
  - {id: s7, uses: primitive:reorder_point, params: {lead_time: $lead_time, service_level: 0.95}, lane: planning, after: [s5]}
checks: [period_completeness, seasonality_detected, baseline_to_beat, backtest_horizon, temporal_holdout, min_rows, duplicates]
outputs: [table, chart, metric, model, report_section, notebook]
swarm:
  lanes: [history, baseline, model, planning]
  min_lanes: 2
  essential: [baseline, model]
  merge: best_score
dataset:
  generator: avaloka.skills.datasets.demand:generate
  seed: 7
  planted_truth:
    - {id: season_period, kind: value, description: "the planted seasonal period, 52 weeks"}
    - {id: stockout_weeks, kind: set, description: "the 9 item-weeks where stock hit zero and recorded demand is censored"}
    - {id: trend_slope, kind: interval, description: "the planted linear trend per week, within its 95 percent interval"}
    - {id: lead_time_days, kind: value, description: "the planted supplier lead time, 14 days"}
  public:
    - {name: "Online Retail II", url: "https://archive.ics.uci.edu/dataset/502", spdx: CC-BY-4.0, attribution: "Chen, D. (2019). Online Retail II [Dataset]. UCI Machine Learning Repository. doi:10.24432/C5CG6D"}
questions:
  - "Forecast demand for each product over the next two months"
  - "What will we sell next quarter by warehouse, given seasonality?"
  - "Which items will stock out at the current reorder point?"
  - "Project weekly order volume with a confidence band"
  - "How much should we order given a two-week supplier lead time?"
references: [Time series decomposition, Exponential smoothing and ETS, Rolling-origin evaluation, Safety stock and reorder points, Censored demand]
---
## Use when
The question asks for future quantities (demand, orders, units) by item, location or in total, or for inventory decisions that depend on such a forecast.

## Clarify first
Ask which column is demand when several quantities exist (ordered vs shipped vs returned), and which time column is the demand date when both order and ship dates are present. Grain is taken from the data; the user is asked only when the question's horizon ("next quarter") is finer than the data's grain allows.

## Method
Profile and trend first, so the history is read before it is modelled. Weeks with zero stock are marked censored and excluded from the fit (not imputed). A seasonal naive baseline (same period last season) is always computed. The ETS fit (additive trend and seasonality at the detected period) is scored against the baseline on a rolling-origin backtest of four folds at the asked horizon; the forecast reported is the winner, and the loser's error is kept as evidence. With a lead time the reorder point is the lead-time demand quantile at the stated service level.

## Statistical guards
A series with fewer than two full seasons refuses seasonality and falls back to a trend baseline, saying so. The backtest never uses future data: folds are contiguous and ordered. The model must beat the seasonal naive on the backtest MAE or the baseline is reported as the forecast. Intervals come from the backtest residuals, not from in-sample fit. Censored weeks are counted and shown.

## Report
Headline: the horizon total with its interval, and whether the model beat the baseline. Charts: history with the forecast band per top item; backtest error by fold. Tables: forecast by item and location; reorder points when a lead time exists. Evidence: seasonal period, backtest MAE for both candidates, censored-week count.
