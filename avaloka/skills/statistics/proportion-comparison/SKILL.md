---
name: proportion-comparison
version: '1.0'
status: ready
description: Decide whether a rate (conversion, defect, response) differs between two groups, with Wilson intervals
  per group and the difference shown in percentage points and relative terms.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 36
- 46
roles:
  required:
  - role: outcome
    hints:
    - converted
    - defective
    - responded
    - churned
    - clicked
    - late
  - role: dimension
    hints:
    - group
    - plant
    - channel
    - region
    - variant
    - cohort
  optional:
  - role: unit_id
    hints:
    - customer_id
    - order_id
    - unit_id
  - role: arm
    hints:
    - treated
    - variant
    - assigned
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: counts
  uses: sql:counts
  params:
    aggregates:
    - count
    - sum_of_target
  lane: online
  query: 'WITH per_unit AS (SELECT {dimension}, {unit_id}, max(CAST({outcome} AS INTEGER)) AS y FROM t GROUP BY
    1, 2)

    SELECT {dimension} AS grp, count(*) AS trials, sum(y) AS successes, avg(y) AS rate

    FROM per_unit GROUP BY 1 ORDER BY 1

    '
  after:
  - profile
- id: per_group_interval
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
    alpha: 0.05
  lane: online
  after:
  - counts
- id: z_test
  uses: primitive:statsmodels.stats.proportion.proportions_ztest
  params:
    alternative: two-sided
  lane: online
  after:
  - per_group_interval
- id: chi_square
  uses: primitive:statsmodels.stats.proportion.proportions_chisquare
  lane: online
  after:
  - z_test
- id: exact_fallback
  uses: primitive:scipy.stats.fisher_exact
  lane: online
  after:
  - chi_square
checks:
- id: exactly_two_groups
  guard: The dimension has exactly two non-null values; three or more is chi_square_independence, one is a refusal.
    The target takes exactly two values after mapping yes/no and true/false; any third value is a refusal that names
    it.
- id: expected_count_min5
  guard: The z-test runs only when every group has at least 10 successes and 10 failures; otherwise Fisher's exact
    test is the headline and the z-test is not shown.
- id: wilson_not_wald
  guard: Per-group intervals are Wilson score intervals; a Wald interval is never reported because it fails near
    0 and 1.
- id: effect_size_reported
  guard: The difference is reported in percentage points and as a relative change with its base rate, never one
    without the other.
- id: clustered_errors
  guard: When an id column exists, repeated ids are collapsed to one outcome per id before counting; the collapse
    is disclosed.
- id: causal_wording
  guard: Unless an arm column records assignment, the groups were observed and the report says "differs between",
    never "effect" or "caused".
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
  generator: avaloka.skills.datasets.proportion_comparison:dataset
  seed: 20261129
  planted_truth:
  - id: higher_group
    kind: label
    description: planted higher_group = "email"
  - id: rate_a
    kind: value
    description: planted rate_a = 0.12
  - id: rate_b
    kind: value
    description: planted rate_b = 0.15
  - id: difference
    kind: value
    description: planted difference = 0.03
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- Do customers acquired by email convert to paid more often than those from paid search?
- Is the late-shipment rate different for carrier A and carrier B?
- Is the defect rate at the night shift higher than at the day shift?
references:
- proportion tests
- Wilson interval
- contingency tables
---
## Use when

The question is about a rate in two groups: "Is the defect rate higher at plant B?",
"Do email leads convert more often than paid leads?". Not for a randomised test with
assignment (use `ab_test_readout`, which also checks the sample ratio), not for three
or more groups (use `chi_square_independence`), not for a numeric measure (use
`two_sample_comparison`).

## Clarify first

- Which column is the yes/no outcome, and which value counts as "yes".
- Which two values of the dimension are compared when it has more than two.
- Whether a row is the unit, or an id is (a customer with three orders is one customer).

## Method

1. `recipe:profile` for roles, nulls and the two values of the target.
2. Successes and trials per group in SQL, after collapsing to one row per id.
3. Wilson score interval for each group's rate.
4. Two-proportion z-test on the difference when every cell has at least 10 successes
   and 10 failures; Fisher's exact test otherwise. The chi-square on the 2×2 table is
   shown as the cross-check.
5. The difference in percentage points with its interval, and the relative change
   against the lower group's rate.

## Statistical guards

The `checks` list is the contract: two groups, a two-valued target, the
normal-approximation count rule decides z versus exact, Wilson intervals only, both
scales for the difference, one outcome per id, associational wording unless the data
record an assignment.

## Report

Headline: "<rate> is <difference> pp higher for <group> (<rate_b> vs <rate_a>,
+<relative>% relative), <test>, p = <p>." Then the group table with Wilson intervals,
a bar chart with error bars, the difference-interval figure and caveats (test chosen
and why, ids collapsed).
