---
name: difference-in-differences
version: '1.0'
status: ready
description: Estimate the change a policy, price or launch caused by comparing treated and untreated units before
  and after, with the parallel-trends assumption tested rather than assumed.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 1
- 37
roles:
  required:
  - role: measure
    hints:
    - revenue
    - orders
    - signups
    - sales
    - units
  - role: arm
    hints:
    - treated
    - region_treated
    - pilot
    - rollout
  - role: timestamp
    hints:
    - date
    - week
    - month
    - period
  - role: unit_id
    hints:
    - store_id
    - region
    - customer_id
    - unit
  optional:
  - role: dimension
    hints:
    - segment
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: panel
  uses: sql:panel
  params:
    aggregate: sum
    by:
    - id
    - period
  lane: online
  query: |
    SELECT {unit_id}, any_value({arm}) AS treated, date_trunc('week', {timestamp}) AS period,
           sum({measure}) AS y
    FROM t GROUP BY 1, 3 ORDER BY 1, 3
  after:
  - profile
- id: pre_trends
  uses: primitive:statsmodels.OLS
  params:
    spec: y ~ treated*period on pre rows
  lane: online
  after:
  - panel
- id: did
  uses: primitive:statsmodels.OLS
  params:
    spec: y ~ treated + post + treated:post
    cov: cluster_by_id
  lane: online
  after:
  - pre_trends
- id: event_plot
  uses: primitive:statsmodels.OLS
  params:
    spec: treated × each relative period
  lane: online
  after:
  - did
checks:
- id: exactly_two_groups
  guard: Exactly two arm values and at least two pre and one post period per unit; a unit observed only after treatment
    is dropped and counted.
- id: parallel_trends_tested
  guard: The treated×period slope on pre-treatment rows is reported with its p-value; p < 0.05 downgrades the finding
    to "associational" and says so. A unit whose treatment flag changes other than at the treatment date is a refusal;
    staggered adoption is out of scope for this skill. The last pre period is also estimated separately; a non-zero
    coefficient there is reported as possible anticipation.
- id: clustered_errors
  guard: Standard errors are clustered by unit; the number of clusters is reported, and fewer than 20 clusters is
    a small_n caveat.
- id: causal_wording
  guard: The report may say "caused" only if parallel trends was not rejected and no switchers were found; otherwise
    "associated with".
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
  generator: avaloka.skills.datasets.difference_in_differences:dataset
  seed: 20261129
  planted_truth:
  - id: effect
    kind: value
    description: planted effect = 12.0
  - id: parallel_trends
    kind: label
    description: planted parallel_trends = true
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Did the loyalty programme lift basket size in the pilot stores?
- What did the new onboarding do to week-4 activity in the regions that got it?
- Did the fee change reduce transactions in treated accounts versus the rest?
references:
- difference-in-differences
- parallel trends
- panel data
- fixed effects
---
## Use when

Some units got a change (a price, a policy, a feature) on a known date and others
did not, and the question is what the change did: "Did the March price change
reduce repeat orders in the pilot regions?". Not for one group before/after with
no comparison (use `campaign_pre_post`), not for randomised arms (use `ab_test_readout`),
not when units adopt on different dates (planned: staggered DiD).

## Clarify first

- The treatment date, if it is not in the data.
- Which column marks treated units, and whether it is fixed per unit.
- The unit of analysis (store, region, customer) and the period grain.

## Method

1. Build a unit × period panel of the measure (sum or mean, stated).
2. Pre-trends: on pre rows, regress y on treated, period index and their interaction;
   the interaction slope is the parallel-trends test.
3. The 2×2 estimator: y ~ treated + post + treated:post with errors clustered by unit;
   the interaction coefficient is the effect.
4. Event-study: treated × each relative period, pre periods as placebos, for the chart.

## Statistical guards

See `checks`: two arms; pre and post for every unit; parallel trends tested, not
assumed; clustered standard errors with the cluster count; no switchers; anticipation
checked; causal wording only when the two preconditions hold.

## Report

Headline: "<measure> changed by <effect> (<interval>) in treated units relative to
control after <date>; pre-trend slope <slope>, p = <p>." Coefficient table, the
event-study chart, and caveats (clusters, dropped units, wording tier).
