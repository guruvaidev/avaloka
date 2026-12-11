---
name: kpi-tie-out
version: '1.0'
status: ready
description: Compute the same KPI from each available source, explain the differences with named reconciling items
  (refunds, FX, timing cut-offs), and fail the tie-out when the unexplained residual exceeds tolerance.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 28
- 6
- 71
roles:
  required:
  - role: dimension
    hints:
    - source
    - system
    - file
    - extract
    - kind
    - line_type
    - entry_type
    - currency
    many: true
  - role: timestamp
    hints:
    - date
    - posting_date
    - order_date
    - period
  - role: measure
    hints:
    - amount
    - revenue
    - value
    - net_amount
  optional:
  - role: unit_id
    hints:
    - order_id
    - transaction_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: align
  uses: sql:align
  params:
    rule: same period boundaries and currency for every source
  lane: online
  query: |
    SELECT {dimension} AS source, kind, {timestamp} AS date, {measure} AS amount, currency
    FROM t
    WHERE date_trunc('quarter', {timestamp}) = (SELECT mode(date_trunc('quarter', {timestamp})) FROM t)
      AND currency = (SELECT mode(currency) FROM t)
  after:
  - profile
- id: per_source
  uses: sql:per_source
  params:
    aggregate:
    - sum
    - count
    by:
    - source
    - period
  lane: online
  query: |
    SELECT {dimension} AS source, date_trunc('quarter', {timestamp}) AS period,
           sum({measure}) AS amount, count(*) AS rows, min({timestamp}) AS first_date, max({timestamp}) AS last_date
    FROM t
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - align
- id: reconciling_items
  uses: sql:reconciling_items
  params:
    candidates:
    - refunds
    - fx
    - timing_cutoff
    - excluded_entities
  lane: online
  query: |
    -- the named reconciling items, measured on the reference source (the one with the most rows);
    -- the cut-off window is a declared number of days, never inferred
    SELECT
      sum({measure}) FILTER (WHERE kind = 'refund') AS refunds,
      sum({measure}) FILTER (WHERE kind = 'gross') AS gross,
      -sum({measure}) FILTER (WHERE kind = 'refund') / NULLIF(sum({measure}) FILTER (WHERE kind = 'gross'), 0) AS refund_share,
      sum({measure}) FILTER (WHERE {timestamp} >= (SELECT max({timestamp}) FROM t) - to_days($cutoff_days - 1)) AS timing_cutoff
    FROM t
    WHERE {dimension} = (SELECT mode({dimension}) FROM t)
  after:
  - per_source
- id: residual
  uses: sql:residual
  params:
    rule: difference minus explained items, as a share of the reference figure
  lane: online
  query: |
    -- items are applied in declared order; the one that closes the gap is named, else the residual is unexplained
    SELECT other.source, reference.amount AS reference_amount, other.amount AS source_amount,
           other.amount - reference.amount AS difference,
           CASE WHEN abs(other.amount - reference.amount) <= $tolerance_pct / 100 * abs(reference.amount) THEN 'none'
                WHEN abs(other.amount - reference.amount + items.timing_cutoff) <= $tolerance_pct / 100 * abs(reference.amount) THEN 'timing_cutoff'
                ELSE 'unexplained' END AS applied_item,
           least(abs(other.amount - reference.amount), abs(other.amount - reference.amount + items.timing_cutoff))
             / NULLIF(abs(reference.amount), 0) * 100 AS residual_pct,
           least(abs(other.amount - reference.amount), abs(other.amount - reference.amount + items.timing_cutoff))
             <= $tolerance_pct / 100 * abs(reference.amount) AS ties_out
    FROM per_source other, per_source reference, reconciling_items items
    WHERE reference.source = (SELECT mode({dimension}) FROM t) AND other.source <> reference.source
    ORDER BY 1
  after:
  - reconciling_items
checks:
- id: unit_consistency
  guard: Sources are brought to the same period boundaries and currency before any difference is computed; a source
    that cannot be aligned is excluded and named. Each difference is stated as source A minus source B with the
    sign, so a refund that reduces one source is not read as an increase in the other.
- id: control_total_tie_out
  guard: Each source's figure is shown with its row count and date range so an empty or truncated extract is visible.
    A reconciling item is a rule over rows (refund lines, orders after a cut-off date, a stated FX rate) with its
    own total; no plug figure is allowed. An unexplained residual above 0.1 percent of the reference figure is a
    failed tie-out in the headline, not a footnote. One source is declared the reference (usually the ledger) and
    every other source is reconciled to it, never pairwise in a loop.
outputs:
- metric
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
  generator: avaloka.skills.datasets.kpi_tie_out:dataset
  seed: 20261129
  planted_truth:
  - id: refund_share
    kind: value
    description: planted refund_share = 0.03
  - id: timing_cutoff_days
    kind: value
    description: planted timing_cutoff_days = 2
  - id: residual_tolerance_pct
    kind: value
    description: planted residual_tolerance_pct = 0.1
questions:
- Does the revenue in the board pack tie to the orders export?
- Why is finance's Q3 revenue 3 percent below the orders total?
- Which part of the gap between the two systems is timing?
references:
- reconciliation
- control totals
- period comparison
---
## Use when

A number appears in two or three places and someone must defend it: "Does the board
pack revenue match finance and the orders export?", "Why does marketing's signup
count differ from the warehouse?". Not for a variance over time (use
`budget_variance_drivers`), not for data-level reconciliation of row sets (use
`cdc_reconciliation`).
Tying a P&L to its ledger is the deep skill `pnl-ledger`; this skill reconciles any KPI across sources.

## Clarify first

- Which source is the reference.
- The period boundaries each source uses, and any cut-off convention.
- Which reconciling items are expected (refunds, FX, intercompany, test accounts).

## Method

1. `recipe:profile` each source; align periods and currency.
2. Compute the KPI per source with row counts and date ranges.
3. Apply candidate reconciling items as rules over the reference source's rows:
   refunds, orders after the cut-off, FX at the stated rate.
4. Residual = difference minus explained items, as a share of the reference figure.
5. Pass when the residual is within 0.1 percent; otherwise the tie-out fails and the
   residual is the headline.

## Statistical guards

Nothing is estimated; the guards prevent plugs: every item is a rule with rows, the
direction and reference are fixed, and the tolerance is applied to the unexplained
part only.

## Report

Headline: "<KPI> for <period>: <reference> <figure>; <source B> differs by <amount>,
explained by refunds <r> and a <d>-day cut-off <t>; unexplained <residual> (<pct>%) —
tie-out <passed/failed>." Figures by source, reconciling items, and caveats.
