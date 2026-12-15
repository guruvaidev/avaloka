---
name: bootstrap-intervals
version: '1.0'
status: ready
description: Put a confidence interval on any summary statistic by resampling, so a median, a ratio or a skewed
  mean carries its uncertainty without a normality assumption.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 36
- 41
roles:
  required:
  - role: measure
    hints:
    - order_value
    - revenue
    - latency
    - claim_amount
    - signups
  optional:
  - role: dimension
    hints:
    - segment
    - region
  - role: unit_id
    hints:
    - customer_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: statistic
  uses: sql:statistic
  params:
    statistics:
    - mean
    - median
    - p90
  lane: online
  query: "SELECT count({measure}) AS n, avg({measure}) AS mean, median({measure}) AS median,\n       quantile_cont({measure},\
    \ 0.9) AS p90, quantile_cont({measure}, 0.9) / median({measure}) AS p90_over_median\nFROM t WHERE {measure}\
    \ IS NOT NULL\n"
  after:
  - profile
- id: mean_interval
  uses: primitive:avaloka.statistics.bootstrap_mean_interval
  params:
    resamples: 2000
    confidence: 0.95
    seed: 0
  lane: online
  after:
  - statistic
- id: analytic
  uses: primitive:avaloka.statistics.analytic_mean_interval
  params:
    confidence: 0.95
  lane: online
  after:
  - mean_interval
- id: bca
  uses: primitive:scipy.stats.bootstrap
  params:
    method: BCa
    n_resamples: 2000
    statistics:
    - median
    - p90_over_median
  lane: sampled_online
  after:
  - analytic
checks:
- id: min_rows
  guard: At least 30 finite values; below that the statistic is reported with no interval and a small_n caveat.
- id: interval_coverage_backtested
  guard: At least 2,000 resamples; the count and the seed are written into the report so the interval reproduces.
- id: rank_test_when_skewed
  guard: For a median, a quantile or a ratio, or when absolute skewness exceeds 1, the BCa method is used; the percentile
    method is reserved for a near-symmetric mean.
- id: robustness_cross_check
  guard: For the mean the normal-approximation interval is computed too; a width ratio outside 0.8–1.25 is reported
    as evidence the data are not normal enough for the analytic form.
- id: clustered_errors
  guard: When an id column exists, resampling is over ids (clusters), not rows, and the report says so.
- id: lane_by_volume
  guard: Above the sampled lane's ceiling the analytic interval for the mean is reported alone, with the reason;
    at that size the two agree to the reported digits.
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
  generator: avaloka.skills.datasets.bootstrap_intervals:dataset
  seed: 20261129
  planted_truth:
  - id: mean
    kind: value
    description: planted mean = 50.0
  - id: p90_over_median
    kind: value
    description: planted p90_over_median = 3.0
  - id: width_ratio_range
    kind: set
    description: planted width_ratio_range = [0.8, 1.25]
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- What is the median order value, with a range I can quote?
- How uncertain is our p90 response time?
- Give me a confidence interval for next month's average signups per day.
references:
- bootstrap
- confidence intervals
- robust statistics
---
## Use when

A single number needs a range around it and the statistic is not a plain mean of
normal-looking data: a median order value, a 90th-percentile latency, a ratio of
two quantiles, or a skewed mean. For a difference between two groups use
`two_sample_comparison`; for a forecast range use `forecast_with_intervals`.

## Clarify first

- Which statistic the number is (mean, median, a percentile, a ratio).
- The confidence level if not 95%.
- Whether rows or customers are the unit (resampling by customer when several rows share one).

## Method

1. `recipe:profile`; the point statistics in SQL.
2. The mean's interval by Avaloka's percentile bootstrap (2,000 resamples, seed 0)
   and by the normal approximation; their width ratio is a normality check.
3. For the median, a quantile or a ratio: the BCa bootstrap with 2,000 resamples.
4. Everything is reported with its resample count and seed.

## Statistical guards

See `checks`: thirty values; 2,000 resamples with a recorded seed; BCa for skewed
or non-mean statistics; the analytic cross-check for the mean; cluster resampling
over ids; the analytic form alone at very large n.

## Report

Headline: "<statistic> of <measure> is <value> (95% interval <lo>–<hi>, BCa,
2,000 resamples)." A table of each statistic with its interval, the bootstrap
histogram, the width-ratio figure, and caveats (method, seed, cluster unit).
