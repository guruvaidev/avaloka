---
name: power-sample-size
version: '1.0'
status: ready
description: Say how many units an experiment needs to detect a stated minimum effect, and how much power a pilot
  or a finished test actually had, before anyone reads its p-value.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 36
roles:
  required:
  - role: arm
    hints:
    - variant
    - arm
    - group
    - treatment
  - role: outcome
    hints:
    - converted
    - clicked
    - purchased
    - retained
  optional:
  - role: measure
    hints:
    - revenue
    - order_value
  - role: dimension
    hints:
    - segment
    - device
    - country
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: arm_rates
  uses: sql:arm_rates
  params:
    aggregates:
    - count
    - sum
    - mean
  lane: online
  query: "SELECT {arm}, count(*) AS n, sum(CAST({outcome} AS INTEGER)) AS successes,\n       avg(CAST({outcome}\
    \ AS DOUBLE)) AS rate\nFROM t WHERE {arm} IS NOT NULL GROUP BY 1 ORDER BY 1\n"
  after:
  - profile
- id: baseline_interval
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
  lane: online
  after:
  - arm_rates
- id: power_proportions
  uses: primitive:statsmodels.stats.power.NormalIndPower
  params:
    alpha: 0.05
    alternative: two-sided
  lane: online
  after:
  - baseline_interval
- id: power_means
  uses: primitive:statsmodels.stats.power.TTestIndPower
  params:
    alpha: 0.05
    alternative: two-sided
  lane: online
  after:
  - power_proportions
checks:
- id: power_declared
  guard: The minimum detectable effect is stated in absolute units (percentage points or the measure's unit); a
    relative lift is converted and both are shown. Alpha is 0.05 two-sided unless the user states otherwise; a one-sided
    choice is written into the report. The baseline rate or standard deviation comes from the data in hand (the
    control arm or the pre-period), never from a default; its Wilson interval is shown. Power computed for the effect
    a finished test observed is labelled "post hoc" and is never used to interpret a non-significant result as "almost
    significant". Power below 0.8 at the observed sample size is reported as underpowered with the sample size that
    would reach 0.8. Power is recomputed per segment the user asks about, because a segment's n is a fraction of
    the total.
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
  generator: avaloka.skills.datasets.power_sample_size:dataset
  seed: 20261129
  planted_truth:
  - id: baseline_rate
    kind: value
    description: planted baseline_rate = 0.04
  - id: pilot_lift_pp
    kind: value
    description: planted pilot_lift_pp = 0.6
  - id: n_per_arm
    kind: value
    description: planted n_per_arm = 3000
  - id: underpowered
    kind: label
    description: planted underpowered = true
  - id: required_n_range
    kind: set
    description: planted required_n_range = [14000, 20000]
  public:
  - name: UCI Online Shoppers Purchasing Intention
    url: https://archive.ics.uci.edu/dataset/468/online+shoppers+purchasing+intention+dataset
    spdx: CC-BY-4.0
    attribution: Sakar, C. & Kastro, Y. (2018). Online Shoppers Purchasing Intention Dataset. UCI Machine Learning
      Repository. doi:10.24432/C5F88Q
questions:
- How many users do we need to detect a half-point conversion lift?
- Was our pricing-page pilot big enough to see the effect we saw?
- How long must the test run at current traffic?
references:
- power analysis
- sample size
- experimental design
- MDE
---
## Use when

Before an experiment: "How many users per arm to see a 0.6-point lift in
conversion?"; after a pilot: "Was this test big enough to find what we hoped?".
The readout itself is `ab_test_readout`; the design of arms and the metric is
`ab_test_design`.

## Clarify first

- The minimum effect worth detecting, in absolute units.
- Whether the outcome is a rate (proportion) or a measure (mean).
- The traffic available per week, to convert a sample size into a duration.

## Method

1. `recipe:profile`; per-arm counts and rates in SQL.
2. The baseline rate (or mean and standard deviation) from the control arm, with
   its Wilson interval.
3. Power at the observed n for the observed difference (labelled post hoc) and for
   the stated MDE, via the normal approximation for proportions or the two-sample
   t power for means.
4. The n per arm that reaches 0.8 power at the MDE, and a power curve over n.

## Statistical guards

See `checks`: MDE in absolute units; two-sided 0.05; variance from the data; post
hoc power labelled and not over-read; underpowered flagged with the n that fixes
it; segments recomputed.

## Report

Headline: "At <n> per arm the test had <power> power to detect a <MDE> lift from a
<baseline> baseline; <required n> per arm reaches 80%." Then the power-by-MDE
table, the power curve, and caveats (one-sided or two-sided, post hoc label).
