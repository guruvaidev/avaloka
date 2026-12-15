---
name: cohort-ltv-curves
version: '1.0'
status: ready
description: Lay out retention by acquisition cohort and age, find the cohort whose curve breaks from the others,
  and keep unobserved cells blank and small cohorts out of the comparison.
domain: customer
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 38
- 25
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - user_id
    - account_id
  - role: timestamp
    hints:
    - activity_date
    - order_date
    - login_date
  optional:
  - role: measure
    hints:
    - amount
    - revenue
  - role: dimension
    hints:
    - plan
    - channel
    - region
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: retention
  uses: recipe:cohort_retention
  params:
    grain: month
  lane: online
  after:
  - profile
- id: curve_compare
  uses: sql:curve_compare
  params:
    age: asked_or_2
    suppress_below_n: 50
  lane: online
  query: |
    WITH cohort AS (
      SELECT {unit_id}, date_trunc('month', min({timestamp})) AS cohort FROM t GROUP BY 1),
    active AS (
      SELECT c.cohort, datediff('month', c.cohort, date_trunc('month', t.{timestamp})) AS age,
             count(DISTINCT t.{unit_id}) AS active_ids
      FROM t JOIN cohort c USING ({unit_id}) GROUP BY 1, 2),
    size AS (SELECT cohort, count(*) AS n FROM cohort GROUP BY 1)
    SELECT a.cohort, s.n, a.active_ids * 1.0 / s.n AS retention
    FROM active a JOIN size s USING (cohort)
    WHERE a.age = $age AND s.n >= 50
    ORDER BY retention
  after:
  - retention
checks:
- id: min_group_n
  guard: Fewer than three cohorts is a refusal (the recipe's min_cohorts gate); fewer than 30 active ids is a refusal.
    Cohorts under 50 ids are drawn but excluded from the comparison and listed as suppressed.
- id: right_censoring
  guard: A cohort-age cell the data has not reached is blank, never zero, and the latest unfinished period is dropped.
    The comparison is at one stated age across cohorts; the lowest cohort is reported with its gap to the median
    of the others, not to the best.
- id: declared_before_running
  guard: Active means any row in the period unless a measure is bound, in which case a positive amount; the definition
    is printed.
- id: causal_wording
  guard: A cohort's curve is what happened to it; the report does not say why without a difference_in_differences
    or ab_test_readout.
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
  generator: avaloka.skills.datasets.cohort_ltv_curves:dataset
  seed: 20261129
  planted_truth:
  - id: dropped_cohort
    kind: label
    description: planted dropped_cohort = "2024-09"
  - id: drop_age
    kind: value
    description: planted drop_age = 2
  - id: min_gap_pp
    kind: value
    description: planted min_gap_pp = 15
  - id: suppressed_cohorts
    kind: value
    description: planted suppressed_cohorts = 1
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Show monthly cohort retention for the last 18 months.
- Which signup cohort fell off fastest after month 2?
- Are the customers we onboarded in Q1 still active?
references:
- cohort analysis
- retention curves
- cohorts
---
## Use when

The question is whether customers acquired at different times keep coming back
at different rates: "Which cohort's retention dropped?", "Do customers from
the spring pay later each quarter?". Retention here is activity; for the value
of a cohort use `customer_lifetime_value`, for who will leave use the `churn`
deep skill.

## Clarify first

- What counts as active (any row, a purchase, a positive amount).
- The grain (month, or week for short histories) and the age to compare at.
- Whether to split by a dimension such as plan or channel.

## Method

1. `recipe:cohort_retention` builds the cohort × age matrix of active ids and the
   size-weighted average curve, dropping the unfinished latest period.
2. At the stated age, cohorts with at least 50 ids are compared; the lowest is
   named with its gap to the median of the others.
3. Cells beyond each cohort's observed age stay blank.

## Statistical guards

See `checks`: three cohorts and 30 ids minimum; small cohorts suppressed;
censored cells blank; the activity definition printed; one age, one comparison,
gap to the median; associational wording.

## Report

Headline: "The <cohort> cohort retains <x>% at month <age>, <gap> points below
the median of the other cohorts." The heatmap, the matrix with blanks, the gap
figure and caveats (suppressed cohorts, dropped period, definition of active).
