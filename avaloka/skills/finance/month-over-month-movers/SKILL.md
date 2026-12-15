---
name: month-over-month-movers
version: '1.0'
status: ready
description: Rank the product lines, accounts or segments that moved most between two months, in absolute and relative
  terms, with small bases, new lines and discontinued lines kept out of the ranking and listed separately.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 23
roles:
  required:
  - role: measure
    hints:
    - revenue
    - sales
    - amount
    - net_sales
  - role: timestamp
    hints:
    - order_date
    - date
    - month
    - period
  - role: dimension
    hints:
    - product_line
    - product
    - sku_family
    - account
    - segment
  optional:
  - role: unit_id
    hints:
    - order_id
    - invoice_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: periods
  uses: recipe:compare_periods
  params:
    grain: month
    window: last_two
  lane: online
  after:
  - profile
- id: by_line
  uses: sql:by_line
  params:
    aggregate:
    - sum
    - count
    by:
    - dimension
    - month
  lane: online
  query: |
    SELECT {dimension} AS line, date_trunc('month', {timestamp}) AS month,
           sum({measure}) AS amount, count(DISTINCT {unit_id}) AS orders
    FROM t
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - periods
- id: completeness
  uses: sql:completeness
  params:
    rule: last posting date is the month's last day
  lane: online
  query: |
    SELECT date_trunc('month', {timestamp}) AS month, max({timestamp}) AS last_posting,
           day(max({timestamp})) < 25 AS incomplete
    FROM t
    GROUP BY 1
    ORDER BY 1
  after:
  - by_line
- id: rank
  uses: sql:rank
  params:
    order_by: abs_change
    pct_only_when: count >= 20 in both months
  lane: online
  query: |
    WITH two AS (
      SELECT line,
             max(amount) FILTER (WHERE month = (SELECT max(month) FROM by_line)) AS amount_b,
             max(amount) FILTER (WHERE month = (SELECT max(month) FROM by_line) - INTERVAL 1 MONTH) AS amount_a,
             max(orders) FILTER (WHERE month = (SELECT max(month) FROM by_line)) AS orders_b,
             max(orders) FILTER (WHERE month = (SELECT max(month) FROM by_line) - INTERVAL 1 MONTH) AS orders_a
      FROM by_line GROUP BY 1
    )
    SELECT line, amount_a, amount_b, amount_b - amount_a AS abs_change,
           CASE WHEN orders_a >= 20 AND orders_b >= 20 THEN (amount_b - amount_a) / NULLIF(amount_a, 0) END AS pct_change,
           CASE WHEN amount_a IS NULL THEN 'new' WHEN amount_b IS NULL THEN 'discontinued' ELSE 'mover' END AS kind
    FROM two
    ORDER BY abs(amount_b - amount_a) DESC NULLS LAST
  after:
  - completeness
checks:
- id: incomplete_period_excluded
  guard: If the later month has no postings after its 25th day it is treated as incomplete and excluded, and the
    comparison moves back one month with a note.
- id: min_group_n
  guard: A relative change is shown only for lines with at least 20 rows in both months; smaller bases appear in
    a separate small-base table with counts.
- id: effect_size_reported
  guard: The ranking is by absolute change; the relative change is shown beside it and never used alone to rank.
    Every mover shows its row count in both months so a change driven by a handful of orders is visible.
- id: control_total_tie_out
  guard: Lines present in only one of the two months are listed as new or discontinued, not ranked as movers. The
    sum of all line changes, including small-base, new and discontinued lines, equals the total change between the
    months.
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
  generator: avaloka.skills.datasets.month_over_month_movers:dataset
  seed: 20261129
  planted_truth:
  - id: movers
    kind: set
    description: planted movers = ["P07", "P12", "P21", "P03", "P30"]
  - id: small_base_excluded
    kind: set
    description: planted small_base_excluded = ["P38", "P39"]
  - id: new
    kind: set
    description: planted new = ["P40"]
  - id: discontinued
    kind: set
    description: planted discontinued = ["P37"]
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which product lines moved most from last month to this month?
- What are the biggest drops in revenue by account since September?
- Which SKUs grew most in October, with order counts?
references:
- period comparison
- movers
- year-over-year
---
## Use when

The question asks what changed most between two months: "Which product lines moved
most from September to October?", "What were the five biggest movers in sales?".
Not for explaining a total variance by hierarchy (use `budget_variance_drivers`),
not for a seasonal comparison against last year (use `yoy_seasonal_comparison`).

## Clarify first

- Which two months, if the question does not say (default: the last two complete ones).
- Which column is the measure when gross and net both exist.
- The dimension to rank: product line, account, customer segment.

## Method

1. `recipe:profile`, then `recipe:compare_periods` at month grain for the two totals.
2. Sum and count the measure by line and month.
3. Completeness: a later month whose last posting is before the 25th is incomplete.
4. Lines present in both months are ranked by absolute change; the relative change is
   shown only when both months have at least 20 rows.
5. Lines present in one month only are listed as new or discontinued.
6. Tie-out: all line changes sum to the total change.

## Statistical guards

The guards are about bases and completeness rather than inference: no percentage on
a small base, no ranking by percentage, no mixing an incomplete month with a complete
one, and every row count shown. A 300% rise on eight orders is in the small-base table,
not the headline.

## Report

Headline: "Between <A> and <B>, <measure> changed by <total>; the five largest movers
were <lines>, three up and two down." The movers table (absolute, relative, counts),
the small-base and new/discontinued tables, a bar chart of the movers, and caveats.
