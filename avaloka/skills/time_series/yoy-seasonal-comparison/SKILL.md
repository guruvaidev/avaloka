---
name: yoy-seasonal-comparison
version: '1.0'
status: ready
description: Read a period-over-period change against the same change a year earlier, so a seasonal rise is not
  reported as growth, with counts, day-count normalisation and the adjusted lift shown together.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 23
- 37
roles:
  required:
  - role: measure
    hints:
    - signups
    - revenue
    - orders
    - sales
  - role: timestamp
    hints:
    - month
    - date
    - week
  optional:
  - role: dimension
    hints:
    - product_line
    - region
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: compare
  uses: recipe:compare_periods
  params:
    window: last_two_periods
  lane: online
  after:
  - profile
- id: baseline
  uses: sql:baseline
  params:
    same_periods_last_year: true
  lane: online
  query: "WITH m AS (SELECT date_trunc('month', {timestamp}) AS period, sum({measure}) AS value FROM t GROUP BY\
    \ 1)\nSELECT period, value, lag(value) OVER (ORDER BY period) AS previous,\n       lag(value, 12) OVER (ORDER\
    \ BY period) AS same_period_last_year,\n       lag(value, 13) OVER (ORDER BY period) AS previous_last_year\n\
    FROM m ORDER BY period DESC LIMIT 1\n"
  after:
  - compare
- id: per_day
  uses: sql:per_day
  params:
    normalise: days_in_period
  lane: online
  query: "SELECT date_trunc('month', {timestamp}) AS period, sum({measure}) AS value,\n       sum({measure}) / date_diff('day',\
    \ date_trunc('month', {timestamp}), date_trunc('month', {timestamp}) + INTERVAL 1 MONTH) AS per_day\nFROM t\
    \ GROUP BY 1 ORDER BY 1\n"
  after:
  - baseline
checks:
- id: min_periods
  guard: The same-period-last-year baseline needs at least 13 months (or 53 weeks); with less, the raw change is
    reported with a "no seasonal baseline" caveat. A single prior year is one observation of the season; the report
    says the baseline is indicative and offers the multi-year average when available.
- id: exposure_offset
  guard: A per-day rate is shown beside the raw change so a 31-day month against a 30-day one is not read as growth.
- id: effect_size_reported
  guard: Every percentage is next to the counts it came from. The adjusted lift is given as a difference of percentages
    and as a ratio ((1+raw)/(1+baseline) − 1); the two are not interchangeable and both are shown.
- id: incomplete_period_excluded
  guard: An incomplete current period is never compared to a complete one; period_gap_audit decides.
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
  generator: avaloka.skills.datasets.yoy_seasonal_comparison:dataset
  seed: 20261129
  planted_truth:
  - id: raw_change_pct
    kind: value
    description: planted raw_change_pct = 22.0
  - id: seasonal_baseline_pct
    kind: value
    description: planted seasonal_baseline_pct = 15.0
  - id: adjusted_lift_pct
    kind: value
    description: planted adjusted_lift_pct = 7.0
  - id: tolerance_pct
    kind: value
    description: planted tolerance_pct = 1.5
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Signups are up 22% after the campaign — how much of that is seasonal?
- Did product line A really grow in Q3 or does it always?
- Compare this month to last, allowing for the season.
references:
- seasonal comparison
- year-over-year
- period comparison
---
## Use when

"Signups are up 22% since the launch" — but every September is up. Use for any
month-over-month or week-over-week claim where a season could explain it. Not for
a treated-versus-control design (`difference_in_differences`), and `campaign_pre_post`
wraps this with a campaign window.

## Clarify first

- The two periods being compared, when the question says "since launch".
- Whether the measure is a count or a sum, and whether returns are netted.

## Method

1. `recipe:compare_periods` for the two latest periods with counts.
2. The same two periods a year earlier; their change is the seasonal baseline.
3. Per-day rates for both comparisons.
4. Adjusted lift as a difference and as a ratio.

## Statistical guards

See `checks`: thirteen months; calendar normalised; counts beside percentages;
both adjustment forms; one year is one sample; incomplete periods excluded.

## Report

Headline: "<measure> rose <raw>% (<n1> → <n2>); the same months last year rose
<base>%, so the seasonally adjusted lift is about <adj> points." Period table,
this-year-vs-last chart, adjusted lift figure, caveats.
