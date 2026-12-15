---
name: regression-discontinuity
version: '1.0'
status: ready
description: Estimate what a rule that switches on at a threshold did, by comparing units just below and just above
  the cutoff, with the bandwidth and manipulation checks that make the jump credible.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 64
roles:
  required:
  - role: measure
    hints:
    - score
    - credit_score
    - age
    - income
    - order_value
    - tenure_days
  - role: outcome
    hints:
    - spend
    - revenue
    - retention
    - usage
  optional:
  - role: arm
    hints:
    - eligible
    - discount_eligible
    - approved
    - treated
  - role: unit_id
    hints:
    - customer_id
    - account_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: bins_around_cutoff
  uses: sql:bins_around_cutoff
  params:
    bin_width: bandwidth / 10
  lane: online
  query: |
    SELECT floor(({measure} - $cutoff) / ($bandwidth / 10)) AS bin,
           count(*) AS n, avg({measure}) AS score, avg({outcome}) AS outcome,
           CASE WHEN {measure} >= $cutoff THEN 1 ELSE 0 END AS right_of_cutoff
    FROM t WHERE abs({measure} - $cutoff) <= $bandwidth
    GROUP BY 1, 5 ORDER BY 1
  after:
  - profile
- id: local_linear
  uses: primitive:statsmodels.OLS
  params:
    spec: y ~ x + T + x:T within bandwidth
    cov: HC1
  lane: online
  after:
  - bins_around_cutoff
- id: bandwidth_sensitivity
  uses: primitive:statsmodels.OLS
  params:
    bandwidths:
    - h
    - h/2
  lane: online
  after:
  - local_linear
- id: density_test
  uses: primitive:scipy.stats.binomtest
  params:
    window: h/2 either side
  lane: online
  after:
  - bandwidth_sensitivity
checks:
- id: declared_before_running
  guard: The threshold value is given or visible as a step in the eligibility column; a cutoff inferred from the
    outcome itself is a refusal.
- id: bandwidth_sensitivity
  guard: Only rows within the bandwidth enter the fit, with a separate slope on each side; a global polynomial is
    never the headline. The jump is re-estimated at half the bandwidth; if the two intervals do not overlap the
    finding is downgraded to "sensitive to bandwidth".
- id: density_continuity
  guard: Counts just below and just above the cutoff are compared with an exact binomial test; p below 0.05 is reported
    as possible manipulation and the causal reading is withdrawn.
- id: min_group_n
  guard: At least 50 rows on each side within the bandwidth, else widen or refuse, and say which.
- id: causal_wording
  guard: '"Caused" may be used only when the density test passes and the bandwidth check holds; otherwise "associated
    with crossing the threshold".'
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
  generator: avaloka.skills.datasets.regression_discontinuity:dataset
  seed: 20261129
  planted_truth:
  - id: jump
    kind: value
    description: planted jump = 15.0
  - id: slope
    kind: value
    description: planted slope = 0.05
  - id: cutoff
    kind: value
    description: planted cutoff = 700
  - id: density_balanced
    kind: label
    description: planted density_balanced = true
  public:
  - name: UCI Default of Credit Card Clients
    url: https://archive.ics.uci.edu/dataset/350/default+of+credit+card+clients
    spdx: CC-BY-4.0
    attribution: Yeh, I-C. (2009). Default of Credit Card Clients. UCI Machine Learning Repository. doi:10.24432/C55S3H
questions:
- What did free shipping above $50 do to basket size right around $50?
- Did the credit line increase at score 700 change next-quarter spend?
- Does the loyalty tier at 10 orders change order frequency for customers near 10?
references:
- regression discontinuity
---
## Use when

A benefit, price or rule applies to everyone at or above a known threshold of a
continuous score and the question is what the rule did: "Did the discount for
scores of 700+ raise spend?". Not when assignment was random (`ab_test_readout`),
not when the threshold is fuzzy or unknown, not for a date threshold with a control
group (`difference_in_differences`).

## Clarify first

- The exact cutoff and whether it is ≥ or >.
- Whether anyone could influence their own score (manipulation).
- The bandwidth, if the user has a view; otherwise a default of one tenth of the range is proposed.

## Method

1. `recipe:profile`; binned means of the outcome either side of the cutoff in SQL.
2. Local linear fit within the bandwidth: outcome on centred score, treatment, and their interaction; the treatment coefficient is the jump.
3. The same at half the bandwidth; overlap of the two intervals is the sensitivity check.
4. Exact binomial test on counts either side of the cutoff within half a bandwidth.

## Statistical guards

See `checks`: known cutoff; local linear with separate slopes; bandwidth halving;
density test; minimum rows per side; conditional causal wording.

## Report

Headline: "Crossing <cutoff> <changed / is associated with> <outcome> by <jump>
(<interval>) at bandwidth <h>; at <h/2>: <jump2> (<interval2>); density p = <p>."
Table of jumps by bandwidth, binned-means chart with both fits, density figure, caveats.
