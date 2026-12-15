---
name: data-contract-checks
version: '1.0'
status: ready
description: Check a delivered table against its agreed contract — column names, types, nullability, allowed values
  and ranges — and list every violation with the rows behind it before the data is used.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 73
- 92
roles:
  required:
  - role: unit_id
    hints:
    - id
    - order_id
    - record_id
  optional:
  - role: measure
    hints:
    - amount
    - quantity
    - price
  - role: dimension
    hints:
    - status
    - channel
    - country
  - role: timestamp
    hints:
    - date
    - created_at
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: columns
  uses: primitive:avaloka.stats.profile_column
  lane: online
  after:
  - profile
- id: roles
  uses: primitive:avaloka.stats.infer_role
  lane: online
  after:
  - columns
- id: schema_diff
  uses: sql:schema_diff
  params:
    rule: contract columns minus delivered columns, and the reverse
  lane: online
  query: |
    WITH delivered AS (SELECT column_name FROM (DESCRIBE t)),
         contract AS (SELECT unnest($contract_columns) AS column_name)
    SELECT 'missing' AS kind, column_name FROM contract WHERE column_name NOT IN (SELECT column_name FROM delivered)
    UNION ALL
    SELECT 'unexpected', column_name FROM delivered WHERE column_name NOT IN (SELECT column_name FROM contract)
  after:
  - roles
- id: value_rules
  uses: sql:value_rules
  params:
    rules:
    - not_null
    - allowed_values
    - min_max
  lane: online
  query: |
    SELECT count(*) FILTER (WHERE {unit_id} IS NULL) AS null_ids,
           count(*) FILTER (WHERE {measure} < $measure_min OR {measure} > $measure_max) AS out_of_range,
           count(*) FILTER (WHERE {dimension} NOT IN (SELECT unnest($allowed_values))) AS unexpected_values,
           count(*) FILTER (WHERE TRY_CAST({timestamp} AS DATE) IS NULL AND {timestamp} IS NOT NULL) AS unparsed_dates
    FROM t
  after:
  - schema_diff
checks:
- id: declared_before_running
  guard: The contract is a structured list of (column, type, nullable, allowed values, range); a check with no contract
    entry is not run and is listed as uncovered. Each violation carries the contract's severity; the headline says
    whether any blocking violation exists.
- id: type_from_values
  guard: A contract column absent from the delivery is reported with the closest-named delivered column as a probable
    rename, and the extra column is listed separately. Type violations are judged on inferred role from the values
    (a numeric column delivered as strings of numbers is a type change), not only on the storage dtype.
- id: rows_listed_not_deleted
  guard: Every range or allowed-value violation reports the row count and up to ten offending values; a rule with
    zero violations is still listed as passed. A value outside the allowed set is reported as a new category with
    its count; it is never coerced to null or to "other".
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
  generator: avaloka.skills.datasets.data_contract_checks:dataset
  seed: 20261129
  planted_truth:
  - id: renamed_column
    kind: set
    description: planted renamed_column = ["customer_id", "cust_id"]
  - id: type_changed_column
    kind: label
    description: planted type_changed_column = "quantity"
  - id: out_of_range_rows
    kind: value
    description: planted out_of_range_rows = 12
  - id: new_category
    kind: value
    description: 'planted new_category = {"column": "status", "value": "on_hold"}'
questions:
- Does today's orders file match the contract?
- Which status values have we never seen before?
- Did any column change type since last month?
references:
- data contracts
- schema evolution
- data quality dimensions
---
## Use when

A file or table arrives on a schedule and must match what was agreed: "Did this
week's feed change shape?", "Are there values the downstream model has never
seen?". Run it before `data_profiling_quality` when a contract exists. Not for
discovering the schema (use `data_profiling_quality`), not for mapping several
differently named files together (use `schema_mapping`).

## Clarify first

- Where the contract lives, or the columns, types and allowed values to use as one.
- Which violations block use and which only warn.
- Whether a renamed column should be accepted under the new name.

## Method

1. `recipe:profile` and `avaloka.stats.profile_column` for every delivered column.
2. Schema diff in SQL: contract columns not delivered, delivered columns not in the
   contract; closest-name pairing proposes renames.
3. `avaloka.stats.infer_role` versus the contract type for each matched column.
4. Value rules in SQL: not-null, allowed values, min/max; counts and examples.
5. A pass/fail list for every rule, with severity from the contract.

## Statistical guards

See `checks`: the contract is data; renames are proposed, not assumed; types are
judged from content; every violation has a count and examples; new categories are
findings; severity decides the headline.

## Report

Headline: "<b> blocking and <w> warning violations against <contract>: <top three>."
Then the schema and value violation tables, the passed-rules table and caveats
(uncovered columns, proposed renames).
