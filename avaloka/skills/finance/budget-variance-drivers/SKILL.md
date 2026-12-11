---
name: budget-variance-drivers
version: '1.0'
status: ready
description: Explain a period-over-period or actual-versus-budget variance by department and account, with ranked
  contributions that tie out to the headline before any driver is named.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 22
- 27
roles:
  required:
  - role: measure
    hints:
    - amount
    - opex
    - actual
    - spend
    - cost
  - role: timestamp
    hints:
    - posting_date
    - period
    - quarter
    - month
  - role: dimension
    hints:
    - department
    - cost_centre
    - account
    - gl_account
    - currency
    - entity
    - region
    many: true
  optional:
  - role: quantity
    hints:
    - budget
    - plan
    - quantity
    - units
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: periods
  uses: recipe:compare_periods
  params:
    grain: quarter
  lane: online
  after:
  - profile
- id: by_department
  uses: sql:by_department
  params:
    aggregate: sum
    by:
    - department
    - period
  lane: online
  query: |
    SELECT {dimension} AS department, date_trunc('quarter', {timestamp}) AS period,
           sum({measure}) AS amount, count(*) AS postings
    FROM t
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - periods
- id: by_account
  uses: sql:by_account
  params:
    aggregate: sum
    by:
    - department
    - account
    - period
  lane: online
  query: |
    SELECT {dimension} AS department, account, date_trunc('quarter', {timestamp}) AS period,
           sum({measure}) AS amount, count(*) AS postings
    FROM t
    GROUP BY 1, 2, 3
    ORDER BY 1, 2, 3
  after:
  - by_department
- id: tie_out
  uses: sql:tie_out
  params:
    rule: sum of contributions equals total variance
  lane: online
  query: |
    WITH per_period AS (
      SELECT date_trunc('quarter', {timestamp}) AS period, sum({measure}) AS total FROM t GROUP BY 1
    ),
    headline AS (
      SELECT max(total) FILTER (WHERE period = (SELECT max(period) FROM per_period))
           - max(total) FILTER (WHERE period = (SELECT min(period) FROM per_period)) AS variance
      FROM per_period
    ),
    contributions AS (
      SELECT {dimension} AS department,
             sum({measure}) FILTER (WHERE date_trunc('quarter', {timestamp}) = (SELECT max(period) FROM per_period))
           - sum({measure}) FILTER (WHERE date_trunc('quarter', {timestamp}) = (SELECT min(period) FROM per_period)) AS contribution
      FROM t GROUP BY 1
    )
    SELECT h.variance, sum(c.contribution) AS contributions_total,
           abs(h.variance - sum(c.contribution)) <= 1 AS ties_out
    FROM headline h, contributions c
    GROUP BY h.variance
  after:
  - by_account
- id: price_volume
  uses: sql:price_volume
  params:
    when: a quantity column is bound
  lane: online
  query: |
    WITH ab AS (
      SELECT {dimension} AS department, account, date_trunc('quarter', {timestamp}) AS period,
             sum({measure}) AS amount, sum({quantity}) AS volume
      FROM t GROUP BY 1, 2, 3
    ),
    paired AS (
      SELECT a.department, a.account,
             a.amount AS amount_a, b.amount AS amount_b, a.volume AS volume_a, b.volume AS volume_b
      FROM ab a JOIN ab b USING (department, account)
      WHERE a.period = (SELECT min(period) FROM ab) AND b.period = (SELECT max(period) FROM ab)
    )
    SELECT department, account,
           amount_b - amount_a AS variance,
           (volume_b - volume_a) * (amount_a / NULLIF(volume_a, 0)) AS volume_effect,
           (amount_b / NULLIF(volume_b, 0) - amount_a / NULLIF(volume_a, 0)) * volume_b AS price_effect
    FROM paired
    ORDER BY abs(variance) DESC
  after:
  - tie_out
checks:
- id: control_total_tie_out
  guard: The department contributions must sum to the headline variance within one currency unit; if they do not,
    no driver is reported and the gap is shown. Departments moving against the total are listed with their offsetting
    amount so the gross movement is visible, not only the net.
- id: unit_consistency
  guard: The report says which direction is adverse (higher cost is adverse for opex, lower revenue is adverse for
    revenue) before any figure is read. All rows are in one currency or converted at a stated rate; mixed currencies
    without a rate are a refusal.
- id: incomplete_period_excluded
  guard: Each compared period has postings through its last day; an incomplete period is excluded and named.
- id: outlier_share
  guard: A single posting larger than 25 percent of its department's variance is listed as a one-off beside the
    ranking, never netted silently.
- id: scope_limit_stated
  guard: The price/volume split is computed only when a quantity column is bound; otherwise it is omitted, not estimated.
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
  generator: avaloka.skills.datasets.budget_variance_drivers:dataset
  seed: 20261129
  planted_truth:
  - id: total_pct
    kind: value
    description: planted total_pct = 11.0
  - id: top_departments
    kind: set
    description: planted top_departments = ["Engineering", "Sales", "Marketing"]
  - id: top_share
    kind: value
    description: planted top_share = 0.8
  - id: offsetting_department
    kind: label
    description: planted offsetting_department = "Facilities"
questions:
- Why is Q3 opex up against Q2, by department?
- Which accounts put marketing over budget this quarter?
- What offset the headcount increase in the cost base?
references:
- variance analysis
- waterfall
- period comparison
---
## Use when

The question is "why is this period's spend (or revenue) different from last period's
or from budget": "Why is Q3 opex up 11% against Q2?", "Which accounts drove the
overrun against plan?". Not for a full P&L with margin lines (use the `pnl_ledger`
deep skill), not for ranking movers without a budget or prior period framing
(use `month_over_month_movers`).

## Clarify first

- Compared against what: the prior period, the same period last year, or a budget column.
- The sign convention when the measure is not obviously cost or revenue.
- The currency, when more than one appears or none is stated.
- Whether a quantity column exists so price and volume can be split.

## Method

1. `recipe:profile` and `recipe:compare_periods` for the two totals and the headline
   percentage.
2. Sum the measure by department and period; contribution = period B minus period A.
3. Tie-out: the sum of contributions equals the headline variance within one unit;
   otherwise stop and show the gap.
4. Rank departments by absolute contribution; report the smallest set that explains
   80 percent of the total, and separately the departments moving against it.
5. Within each named department, repeat by account; list postings above 25 percent of
   the department's variance as one-offs.
6. When a quantity column is bound, split each account's variance into price and volume
   with the standard decomposition and state which base was held fixed.

## Statistical guards

No inference is involved; the guards are accounting ones. The tie-out is a hard gate,
the sign convention and currency are declared, incomplete periods are excluded, and
one-offs are shown rather than netted. A waterfall is drawn from the same table that
ties out, so every bar has rows behind it.

## Report

Headline: "<measure> rose <pct>% (<amount>) from <A> to <B>; <n> departments explain
<share>% of the increase, offset by <department> (<amount>)." Then the waterfall, the
department table, the account detail for the named departments, the one-offs, and
caveats (periods, currency, convention).
