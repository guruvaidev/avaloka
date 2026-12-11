---
name: funnel-conversion
version: '1.0'
status: ready
description: Count distinct users at each ordered stage, compute step conversion by segment, and test the one step
  where segments differ most, with the comparison corrected for the number of steps.
domain: marketing
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 36
- 64
roles:
  required:
  - role: unit_id
    hints:
    - user_id
    - visitor_id
    - session_id
    - lead_id
  - role: stage
    hints:
    - stage
    - step
    - event
    - status
    - funnel_stage
  optional:
  - role: dimension
    hints:
    - segment
    - device
    - channel
    - plan
  - role: timestamp
    hints:
    - event_time
    - timestamp
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: users_per_stage
  uses: sql:users_per_stage
  params:
    count: distinct_users
    by:
    - segment
    - stage
  lane: online
  query: 'SELECT {dimension}, {stage}, count(DISTINCT {unit_id}) AS users

    FROM t GROUP BY 1, 2

    '
  after:
  - profile
- id: step_rates
  uses: sql:step_rates
  params:
    rate: users_at_next / users_at_stage
  lane: online
  query: "-- the stage order is declared, never inferred from the data\nWITH per_stage AS (\n  SELECT {dimension},\
    \ {stage}, count(DISTINCT {unit_id}) AS users FROM t GROUP BY 1, 2),\nordered AS (\n  SELECT *, list_position(['visit',\
    \ 'view_product', 'add_to_cart', 'checkout', 'purchase'], {stage}) AS step\n  FROM per_stage)\nSELECT a.{dimension},\
    \ a.step, a.{stage} AS from_stage, b.{stage} AS to_stage,\n       a.users AS users_at_stage, b.users AS users_at_next,\
    \ b.users * 1.0 / a.users AS step_rate\nFROM ordered a JOIN ordered b ON a.{dimension} = b.{dimension} AND b.step\
    \ = a.step + 1\nORDER BY 1, 2\n"
  after:
  - users_per_stage
- id: gap_test
  uses: primitive:statsmodels.stats.proportion.proportions_ztest
  params:
    step: largest_gap
    bonferroni_over: steps
  lane: online
  after:
  - step_rates
checks:
- id: declared_before_running
  guard: The stage order is taken from the user or inferred from first-seen times and printed; a stage not in the
    order is reported, not silently dropped. Users are included by the window of their first stage; the window is
    stated so late-stage events from earlier entrants are not counted.
- id: duplicates
  guard: Each stage counts distinct ids, so a duplicated event never inflates a stage.
- id: multiple_testing_control
  guard: Only the step with the largest segment gap is tested, and its p-value is multiplied by the number of steps
    (Bonferroni).
- id: min_group_n
  guard: A step with fewer than 100 users entering it in either segment is shown but not tested.
- id: exactly_two_groups
  guard: The gap test compares two segments; more are reported descriptively and the user is asked which pair matters.
outputs:
- metric
- chart
- table
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.funnel_conversion:dataset
  seed: 20261129
  planted_truth:
  - id: leaking_step
    kind: value
    description: planted leaking_step = 3
  - id: leaking_segment
    kind: label
    description: planted leaking_segment = "mobile"
  - id: gap_pp
    kind: value
    description: planted gap_pp = 20
  - id: step_rates_desktop
    kind: set
    description: planted step_rates_desktop = [0.6, 0.5, 0.7, 0.8]
  public:
  - name: UCI Online Shoppers Purchasing Intention
    url: https://archive.ics.uci.edu/dataset/468/online+shoppers+purchasing+intention+dataset
    spdx: CC-BY-4.0
    attribution: Sakar, C. & Kastro, Y. (2018). Online Shoppers Purchasing Intention Dataset. UCI Machine Learning
      Repository. doi:10.24432/C5F88Q
questions:
- Where in the signup funnel do we lose people?
- Do mobile and desktop drop at the same step?
- Which stage of the sales pipeline has the lowest conversion this quarter?
references:
- funnel analysis
- conversion rates
- proportion tests
---
## Use when

Users move through ordered stages and the question is where they drop and
whether one group drops more: "Where do mobile users leave the checkout?",
"Which pipeline stage loses the most deals?". Not for comparing two randomised
variants of one step (`ab_test_readout`).

## Clarify first

- The stage order, if the stage names do not make it obvious.
- The unit (user, session, lead) and the time window of entry.
- Which two segments to compare, when there are more.

## Method

1. Stage order declared; distinct users per stage per segment (SQL).
2. Step conversion = users at the next stage / users at this stage.
3. The step with the largest gap between the two segments is tested with a
   two-proportion z-test; the p-value is Bonferroni-corrected over the steps.

## Statistical guards

See `checks`: declared order; users not events; a fixed entry window; one
corrected test; a floor of 100 entering users; two segments.

## Report

Headline: "Mobile converts <rate> from <stage> to <next> against <rate> on
desktop, a <gap>-point gap (p = <p> after correction); the other steps are within
<x> points." Funnel chart per segment, the step table, caveats.
