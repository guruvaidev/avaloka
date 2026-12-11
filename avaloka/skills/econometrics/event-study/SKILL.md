---
name: event-study
version: '1.0'
status: ready
description: Measure the abnormal movement around a dated event for many units against a benchmark fitted before
  the event, with the window, the benchmark and the cross-sectional test made explicit.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 37
roles:
  required:
  - role: unit_id
    hints:
    - ticker
    - store_id
    - account_id
    - region
  - role: timestamp
    hints:
    - date
    - day
    - week
  - role: measure
    hints:
    - return
    - sales
    - visits
    - orders
  - role: key
    hints:
    - event_date
    - announcement_date
    - launch_date
  optional:
  - role: arm
    hints:
    - treated
    - affected
    - exposed
  - role: outcome
    hints:
    - market_return
    - benchmark
    - category_sales
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: relative_days
  uses: sql:relative_days
  params:
    rel_day: trading-day index minus event index
  lane: online
  query: |
    WITH indexed AS (
      SELECT {unit_id}, {timestamp}, {measure}, {key},
             row_number() OVER (PARTITION BY {unit_id} ORDER BY {timestamp}) AS day_index,
             min(CASE WHEN {timestamp} >= event_date THEN 1 END) OVER (PARTITION BY {unit_id}) AS has_event
      FROM t),
    event AS (
      SELECT {unit_id}, min(day_index) AS event_index FROM indexed
      WHERE {timestamp} >= (SELECT any_value(event_date) FROM t t2 WHERE t2.{unit_id} = indexed.{unit_id})
      GROUP BY 1)
    SELECT i.{unit_id}, i.{timestamp}, i.{measure}, i.{key}, i.day_index - e.event_index AS rel_day
    FROM indexed i JOIN event e USING ({unit_id})
  after:
  - profile
- id: period_return
  uses: primitive:avaloka.statistics.compute_statistic
  params:
    method: period_return
  lane: online
  after:
  - relative_days
- id: benchmark_model
  uses: primitive:statsmodels.OLS
  params:
    spec: unit ~ benchmark on estimation window
  lane: online
  after:
  - period_return
- id: car_test
  uses: primitive:scipy.stats.ttest_ind
  params:
    alternative: two-sided
    true: cumulative abnormal values, treated vs control
  lane: online
  after:
  - benchmark_model
checks:
- id: as_of_date
  guard: The estimation window ends at least 5 periods before the event window starts; overlap is a refusal.
- id: min_group_n
  guard: At least 30 units per group for the cross-sectional test; fewer is a small_n caveat and no p-value is headlined.
- id: baseline_to_beat
  guard: A market or category benchmark series is required; without one the abnormal value is the deviation from
    the unit's own pre-event mean and is labelled "mean-adjusted". When an unaffected group exists its cumulative
    abnormal value is shown beside the affected group's; the difference is the headline figure.
- id: declared_before_running
  guard: The event window (default −1 to +1) and estimation window are stated in the headline; the result is never
    reported without them.
- id: clustered_errors
  guard: When all units share one event date, the report says the cross-sectional test treats the common shock as
    removed by the benchmark, and names this as the main assumption.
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
  generator: avaloka.skills.datasets.event_study:dataset
  seed: 20261129
  planted_truth:
  - id: treated_car
    kind: value
    description: planted treated_car = 0.02
  - id: control_car
    kind: value
    description: planted control_car = 0.0
questions:
- Did the pricing announcement produce abnormal returns for the affected tickers?
- What happened to store sales in the three days around the recall notice?
- Did the outage day show abnormal order volume for affected regions?
references:
- event studies
- abnormal returns
- OLS
---
## Use when

Many units have a measurable series and something happened on a known date to some
or all of them: "Did the announcement move the affected tickers?", "What did the
recall do to sales at affected stores versus the rest?". Not for a single series
before/after (`campaign_pre_post`), not for a staggered rollout across units
(`difference_in_differences` for the two-period case).

## Clarify first

- The event date (one for all, or one per unit).
- The benchmark series (market index, category sales) and the windows.
- Which units were affected, if not all.

## Method

1. `recipe:profile`; relative-day index per unit in SQL.
2. Per unit, fit value on benchmark over the estimation window; predict in the event window; abnormal value is the residual.
3. Cumulative abnormal value per unit over the event window; mean and t-interval per group.
4. Treated versus control comparison when a control group exists.

## Statistical guards

See `checks`: estimation window excludes the event; thirty units per group;
benchmark required or labelled mean-adjusted; windows in the headline; the common
event-date assumption named; control shown.

## Report

Headline: "Over [−1, +1] around <date>, affected units moved <car> (<interval>)
beyond the benchmark; unaffected units <car0> (<interval0>)." Table by group, the
mean abnormal value by relative day, interval figure, caveats.
