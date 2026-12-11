---
name: propensity-matching
version: '1.0'
status: ready
description: Estimate the effect of a programme people chose to join by matching each participant to a non-participant
  with the same propensity to join, and show the balance that justifies the comparison.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 20
- 66
roles:
  required:
  - role: arm
    hints:
    - enrolled
    - participant
    - treated
    - adopted
    - member
  - role: outcome
    hints:
    - spend
    - revenue
    - usage
    - retention_days
  - role: measure
    hints:
    - age
    - income
    - tenure
    - prior_purchases
    - visits
  optional:
  - role: dimension
    hints:
    - region
    - plan
    - channel
  - role: unit_id
    hints:
    - customer_id
    - account_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: naive_difference
  uses: sql:naive_difference
  params:
    aggregates:
    - count
    - mean
    by: arm
  lane: online
  query: |
    SELECT {arm}, count(*) AS n, avg({outcome}) AS mean_outcome, var_samp({outcome}) AS variance
    FROM t GROUP BY 1 ORDER BY 1
  after:
  - profile
- id: propensity
  uses: primitive:sklearn.linear_model.LogisticRegression
  params:
    output: logit
  lane: online
  after:
  - naive_difference
- id: match
  uses: primitive:sklearn.neighbors.NearestNeighbors
  params:
    ratio: '1:1'
    caliper: 0.2 SD of the logit
    replacement: false
  lane: online
  after:
  - propensity
- id: paired_estimate
  uses: primitive:scipy.stats.ttest_rel
  lane: online
  after:
  - match
checks:
- id: overlap_balance
  guard: Every matching covariate must be measured before the programme started; a covariate recorded after is excluded
    and named. Pairs are formed within 0.2 standard deviations of the propensity logit; participants with no control
    inside the caliper are left unmatched and counted. Standardised mean differences before and after matching are
    reported for every covariate; any |SMD| ≥ 0.1 after matching is a caveat and the estimate is "partially adjusted".
    The propensity range of both groups is reported; estimates outside the common support are not made.
- id: baseline_to_beat
  guard: The raw difference in means is shown beside the matched estimate; the gap is the selection the matching
    removed.
- id: causal_wording
  guard: The headline reads "estimated effect under selection-on-observables"; unmeasured confounding is named as
    the assumption.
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
  generator: avaloka.skills.datasets.propensity_matching:dataset
  seed: 20261129
  planted_truth:
  - id: effect
    kind: value
    description: planted effect = 5.0
  - id: naive_biased
    kind: label
    description: planted naive_biased = true
  - id: balanced_after_matching
    kind: label
    description: planted balanced_after_matching = true
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- Do customers who enrolled in the loyalty programme spend more because of it?
- Did staff who took the training course close more, allowing for who chose to take it?
- What is the adoption effect of the new feature once we match on prior usage?
references:
- propensity scores
- matching
- logistic regression
---
## Use when

Units chose a programme (loyalty, training, a feature) and the question is what
the programme did, when participants plainly differ from non-participants: "Do
loyalty members spend more because of the programme?". Not for random assignment
(`ab_test_readout`), not when a threshold rule decided eligibility
(`regression_discontinuity`), not when an instrument exists (`instrumental_variables`).

## Clarify first

- When the programme started, so that only earlier covariates are used.
- Which covariates drove the choice to join.
- Whether 1:1 matching without replacement is acceptable (it discards controls).

## Method

1. `recipe:profile`; the naive difference in means by arm in SQL.
2. Logistic regression of participation on the pre-treatment covariates; the logit is the score.
3. Nearest-neighbour 1:1 matching on the logit within the caliper, controls used once.
4. Paired difference on the matched pairs with its interval; standardised mean differences before and after.

## Statistical guards

See `checks`: pre-treatment covariates; caliper; balance table; common support;
naive beside matched; selection-on-observables wording.

## Report

Headline: "Under selection-on-observables, the programme's estimated effect on
<outcome> is <effect> (<interval>) from <k> matched pairs; the raw difference was
<naive>." Balance table, matched-versus-naive figure, overlap chart, caveats.
