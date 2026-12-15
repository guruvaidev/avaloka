---
name: ab-test-design
version: '1.0'
status: ready
description: Size an experiment from historical traffic and conversion, giving visitors per arm for a stated absolute
  minimum detectable effect, power and alpha, and the whole weeks it will take.
domain: marketing
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 36
roles:
  required:
  - role: timestamp
    hints:
    - week
    - date
    - day
  - role: measure
    hints:
    - visitors
    - sessions
    - users
    - conversions
    - orders
  optional:
  - role: dimension
    hints:
    - segment
    - device
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: baseline
  uses: sql:baseline
  params:
    rate: sum_conversions / sum_visitors
    weekly_traffic: mean
  lane: online
  query: "-- the history is one row per week: visitors is the denominator column the Method names\nWITH weekly AS\
    \ (\n  SELECT date_trunc('week', {timestamp}) AS week, sum(visitors) AS visitors, sum({measure}) AS conversions\n\
    \  FROM t GROUP BY 1)\nSELECT sum(conversions) * 1.0 / sum(visitors) AS baseline_rate,\n       avg(visitors)\
    \ AS weekly_traffic, count(*) AS weeks\nFROM weekly\n"
  after:
  - profile
- id: power_binary
  uses: primitive:statsmodels.stats.power.NormalIndPower
  params:
    effect: cohens_h
    alpha: 0.05
    power: 0.8
    alternative: two-sided
  lane: online
  after:
  - baseline
- id: power_continuous
  uses: primitive:statsmodels.stats.power.TTestIndPower
  params:
    effect: mde / historical_sd
  lane: online
  after:
  - power_binary
checks:
- id: power_declared
  guard: The minimum detectable effect is taken and reported in absolute units (points of conversion, currency of
    revenue); a relative MDE is converted and both are printed. Two-sided alpha 0.05 unless the user states a pre-registered
    one-sided hypothesis, in which case the report says so. The baseline rate or standard deviation comes from at
    least 4 weeks of history; less is a refusal to size. Duration is rounded up to whole weeks and is at least one
    week, because day-of-week mix changes the metric. If only a share of traffic enters the test, duration uses
    that share and the share is printed.
- id: no_peeking
  guard: One primary metric is sized; secondary metrics are listed as unsized.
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
  generator: avaloka.skills.datasets.ab_test_design:dataset
  seed: 20261129
  planted_truth:
  - id: baseline_rate
    kind: value
    description: planted baseline_rate = 0.05
  - id: mde_abs
    kind: value
    description: planted mde_abs = 0.005
  - id: n_per_arm
    kind: value
    description: planted n_per_arm = 31234
  - id: weeks
    kind: value
    description: planted weeks = 4
  public:
  - name: UCI Online Shoppers Purchasing Intention
    url: https://archive.ics.uci.edu/dataset/468/online+shoppers+purchasing+intention+dataset
    spdx: CC-BY-4.0
    attribution: Sakar, C. & Kastro, Y. (2018). Online Shoppers Purchasing Intention Dataset. UCI Machine Learning
      Repository. doi:10.24432/C5F88Q
questions:
- How big does the checkout test need to be to see a 0.5-point lift?
- Can we detect a 3 % revenue-per-visitor change in two weeks?
- What is the smallest lift we could detect with the traffic we have?
references:
- experimental design
- MDE
- power analysis
- sample size
---
## Use when

Before an experiment: "How many visitors do we need to detect a half-point lift?",
"How long must the pricing-page test run?". After the experiment, use
`ab_test_readout`. For the general power question outside experiments, use
`power_sample_size`.

## Clarify first

- The primary metric and whether it is a rate or an amount.
- The MDE, in absolute units, and the share of traffic entering the test.
- Power and alpha if not 0.8 and 0.05; one-sided only if pre-registered.

## Method

1. Baseline rate (or mean and standard deviation) and mean weekly traffic from history.
2. Binary metric: Cohen's h between baseline and baseline + MDE, n per arm from
   `NormalIndPower`. Continuous metric: d = MDE / sd, n from `TTestIndPower`.
3. Weeks = ceil(2n / weekly traffic entering the test), minimum one.

## Statistical guards

See `checks`: absolute MDE; two-sided by default; variance from at least four
weeks; whole weekly cycles; traffic share; one primary metric.

## Report

Headline: "To detect a <MDE> lift from <baseline> at 80 % power (two-sided
α 0.05) you need <n> per arm, about <weeks> weeks at <traffic>/week." The design
table and a power curve over sample size; caveats.
