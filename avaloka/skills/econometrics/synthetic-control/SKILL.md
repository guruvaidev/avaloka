---
name: synthetic-control
version: '1.0'
status: planned
description: Estimate what a change did to one treated unit by building a weighted combination of untreated units
  that tracked it before the change, with placebo units for the uncertainty.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 37
- 66
roles:
  required:
  - role: unit_id
    hints:
    - region
    - store_id
    - market
    - country
  - role: timestamp
    hints:
    - month
    - week
    - date
  - role: measure
    hints:
    - sales
    - revenue
    - visits
    - signups
  - role: arm
    hints:
    - treated
    - pilot
    - rollout
  optional:
  - role: dimension
    hints:
    - segment
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: panel
  uses: sql:panel
  params:
    pivot: unit × period
  lane: online
  query: |
    SELECT {unit_id}, any_value({arm}) AS treated, date_trunc('month', {timestamp}) AS period,
           sum({measure}) AS y
    FROM t GROUP BY 1, 3 ORDER BY 1, 3
  after:
  - profile
- id: donor_weights
  uses: primitive:causal.synthetic_control
  params:
    pre_period_fit: true
    placebos: in_space
  lane: online
  after:
  - panel
- id: trend
  uses: recipe:trend
  lane: online
  after:
  - donor_weights
checks:
- id: exactly_two_groups
  guard: Exactly one treated unit; several treated units go to difference_in_differences or are run one at a time
    with the multiplicity stated.
- id: parallel_trends_tested
  guard: The pre-period root mean squared gap between the unit and its synthetic version is reported; a gap above
    10% of the unit's pre-period mean withdraws the estimate. The last two pre periods are also checked for a gap;
    a gap there is reported as possible anticipation.
- id: min_group_n
  guard: At least 10 untreated donors over the whole period; donors with any missing period are dropped and counted.
- id: robustness_cross_check
  guard: The post/pre gap ratio for the treated unit is ranked against the same ratio for every donor treated in
    placebo; the rank is the reported uncertainty, not a p-value from a model.
- id: causal_wording
  guard: '"Caused" is used only when the pre-period fit passes and the placebo rank is in the top 5%; otherwise
    "the gap after the change was".'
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
  generator: avaloka.skills.datasets.synthetic_control:dataset
  seed: 20261129
  planted_truth:
  - id: effect_pct
    kind: value
    description: planted effect_pct = 10
  - id: treatment_month
    kind: value
    description: planted treatment_month = 25
questions:
- What did the regional pilot do to sales compared with a synthetic North?
- Did the new store format lift visits versus a weighted mix of comparable stores?
- How much of the Q3 rise in the treated market is beyond its synthetic path?
references:
- synthetic control
- panel data
---
## Use when

One region, store or market got a change and many comparable units did not, and
the question is what the change did to that one unit: "What did the pilot do to
sales in the North region?". Not for several treated units with a common date
(`difference_in_differences`), not without a donor pool.

## Clarify first

- The treated unit and the date of the change.
- Which units may serve as donors (none affected, none with spillovers).
- The outcome series and its grain.

## Method

1. `recipe:profile`; the unit × period panel in SQL.
2. Donor weights that reproduce the treated unit's pre-period path (non-negative, summing to one).
3. The post-period gap between actual and synthetic is the estimate per period and in total.
4. In-space placebos: every donor treated in turn; the treated unit's gap ratio is ranked.

This skill is **planned**: the weight solver and placebo loop are the missing
primitive `causal.synthetic_control`. Until it lands the planner routes the question
to `difference_in_differences` when a control group with a common date exists.

## Statistical guards

See `checks`: one treated unit; pre-period fit threshold; donor pool size; placebo
rank as the uncertainty; anticipation check; conditional causal wording.

## Report

Headline: "After <date>, <unit> ran <gap>% above its synthetic counterpart
(pre-period RMSE <rmse>, placebo rank <k> of <n>)." Donor-weight table, the two
paths on one chart, the placebo figure, caveats.
