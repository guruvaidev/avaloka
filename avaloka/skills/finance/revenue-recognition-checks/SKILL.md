---
name: revenue-recognition-checks
version: '1.0'
status: ready
description: Test recognised revenue against the contract schedule with row-level rules (straight-line amount, nothing
  before start, cumulative recognised within billing, deferred balance ties) and list each exception with its rows.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 28
- 60
roles:
  required:
  - role: unit_id
    hints:
    - contract_id
    - subscription_id
    - agreement_id
  - role: timestamp
    hints:
    - period
    - recognition_month
    - month
    - start_date
    - service_start
    - contract_start
    many: true
  - role: measure
    hints:
    - recognised_amount
    - revenue_recognised
    - recognized
    - contract_value
    - tcv
    - total_value
    - billed_to_date
    - invoiced_cumulative
    - billed
    - term_months
    - term
    - duration_months
    many: true
  optional:
  - role: dimension
    hints:
    - currency
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: ledger_tie
  uses: sql:ledger_tie
  params:
    rule: sum of recognised rows equals the ledger revenue total per period
  lane: online
  query: |
    -- recognised_amount, contract_value, billed_to_date and term_months are the columns bound to {measure} (many)
    SELECT date_trunc('month', {timestamp}) AS period,
           sum(recognised_amount) AS recognised, max(ledger_total) AS ledger_total,
           abs(sum(recognised_amount) - max(ledger_total)) <= 1 AS ties_out
    FROM t
    GROUP BY 1
    ORDER BY 1
  after:
  - profile
- id: schedule
  uses: sql:schedule
  params:
    rule: monthly recognised equals contract value / term months within one unit
  lane: online
  query: |
    SELECT {unit_id} AS contract_id, date_trunc('month', {timestamp}) AS period,
           recognised_amount, contract_value / term_months AS straight_line,
           abs(recognised_amount - contract_value / term_months) > 1 AS mismatch
    FROM t
    WHERE recognised_amount IS NOT NULL
    ORDER BY 1, 2
  after:
  - ledger_tie
- id: before_start
  uses: sql:before_start
  params:
    rule: no recognised row dated before the contract start month
  lane: online
  query: |
    SELECT {unit_id} AS contract_id, date_trunc('month', {timestamp}) AS period, start_date, recognised_amount
    FROM t
    WHERE recognised_amount IS NOT NULL
      AND date_trunc('month', {timestamp}) < date_trunc('month', start_date)
    ORDER BY 1, 2
  after:
  - schedule
- id: within_billing
  uses: sql:within_billing
  params:
    rule: cumulative recognised never exceeds billed to date
  lane: online
  query: |
    SELECT {unit_id} AS contract_id, date_trunc('month', {timestamp}) AS period,
           sum(recognised_amount) OVER (PARTITION BY {unit_id} ORDER BY {timestamp}) AS cumulative_recognised,
           billed_to_date,
           sum(recognised_amount) OVER (PARTITION BY {unit_id} ORDER BY {timestamp}) > billed_to_date + 1 AS over_recognised
    FROM t
    WHERE recognised_amount IS NOT NULL
    QUALIFY over_recognised
    ORDER BY 1, 2
  after:
  - before_start
- id: deferred_balance
  uses: sql:deferred_balance
  params:
    rule: billed to date minus cumulative recognised is non-negative for clean contracts
  lane: online
  query: |
    WITH exceptions AS (
      SELECT contract_id FROM schedule WHERE mismatch
      UNION SELECT contract_id FROM before_start
      UNION SELECT contract_id FROM within_billing
    )
    SELECT {unit_id} AS contract_id, {dimension} AS currency, date_trunc('month', {timestamp}) AS period,
           billed_to_date - sum(recognised_amount) OVER (PARTITION BY {unit_id} ORDER BY {timestamp}) AS deferred_balance
    FROM t
    WHERE {unit_id} NOT IN (SELECT contract_id FROM exceptions)
    QUALIFY deferred_balance < -1
    ORDER BY 1, 3
  after:
  - within_billing
checks:
- id: control_total_tie_out
  guard: The recognised rows must sum to the ledger's revenue per period before any exception is listed; a gap there
    is the first finding and the rule results are withheld. A contract appears under each rule it fails; the headline
    counts contracts per rule and separately the number of distinct contracts with any exception.
- id: rows_listed_not_deleted
  guard: Every exception is a named rule applied to one contract-period row, listed with the row; there is no aggregate
    judgement of under- or over-recognition.
- id: unit_consistency
  guard: Periods are calendar months ending on the last day; a start date mid-month is recognised from that month,
    and the convention is stated. Rules compare amounts within one contract's currency; contracts are never summed
    across currencies without a stated rate.
- id: declared_before_running
  guard: The schedule rule assumes straight-line recognition only when the contract type says so or the user confirms
    it; usage-based contracts are excluded from that rule and named.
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
  generator: avaloka.skills.datasets.revenue_recognition_checks:dataset
  seed: 20261129
  planted_truth:
  - id: over_recognised
    kind: value
    description: planted over_recognised = 7
  - id: before_start
    kind: value
    description: planted before_start = 4
  - id: schedule_mismatch
    kind: value
    description: planted schedule_mismatch = 5
  - id: clean_contracts_tie_out
    kind: label
    description: planted clean_contracts_tie_out = true
questions:
- Is any revenue recognised before the contract started?
- Which contracts have recognised more than they have billed?
- Does the deferred revenue balance tie to the contracts?
references:
- revenue recognition
- deferred revenue
- reconciliation
---
## Use when

Finance or audit wants recognised revenue tested against contracts before a close or a
board pack: "Is anything recognised ahead of billing?", "Do the schedules match the
contract values?". Not for building the schedule itself, not for a full ledger review
(use the `pnl_ledger` deep skill).

## Clarify first

- Whether recognition is straight-line for every contract, or only for some types.
- Whether a billed-to-date column exists; without it the within-billing rule cannot run.
- The ledger total per period to tie to, if it is in another file.

## Method

1. `recipe:profile`; tie the recognised rows to the ledger total per period.
2. Schedule rule: monthly amount equals contract value over term months, within one unit.
3. Before-start rule: no recognised row in a month before the start month.
4. Within-billing rule: cumulative recognised per contract never exceeds billed to date.
5. Deferred balance: billed minus cumulative recognised, per period, for contracts with no
   exception; it must be non-negative and is reported as a tie-out.

## Statistical guards

None of these are statistical tests; the guards are accounting controls: tie the total
first, keep every exception at row level, state the month-end and currency conventions,
and apply the straight-line rule only where it is the stated policy.

## Report

Headline: "<n> of <N> contracts have exceptions: <a> over-recognised against billing,
<b> recognised before start, <c> schedule mismatches; the remaining <m> tie out with a
deferred balance of <amount>." Then the rule tables with rows and caveats.
