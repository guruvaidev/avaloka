---
name: schema-mapping
version: '1.0'
status: planned
description: Map the columns of several files that describe the same thing under different names and types onto
  one schema, with a confidence per mapping and the unmapped columns listed.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 34
- 47
roles:
  required:
  - role: measure
    hints:
    - qty
    - quantity
    - units_sold
    - amount
    - revenue
  - role: timestamp
    hints:
    - date
    - order_date
    - dt
    - period
  optional:
  - role: unit_id
    hints:
    - sku
    - product_id
    - item
  - role: dimension
    hints:
    - region
    - store
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: name_match
  uses: sql:name_match
  params:
    rule: normalised name equality and synonym list
  lane: online
  query: |
    SELECT a.file AS left_file, a."column" AS left_column, b.file AS right_file, b."column" AS right_column
    FROM (SELECT DISTINCT file, "column" FROM t) a JOIN (SELECT DISTINCT file, "column" FROM t) b
      ON a.file < b.file
     AND lower(regexp_replace(a."column", '[^a-z0-9]', '', 'g')) = lower(regexp_replace(b."column", '[^a-z0-9]', '', 'g'))
  after:
  - profile
- id: value_match
  uses: primitive:schema.embedding_match
  params:
    sample_rows: 200
    threshold: 0.8
  lane: online
  after:
  - name_match
- id: type_check
  uses: primitive:avaloka.stats.infer_role
  lane: online
  after:
  - value_match
- id: union
  uses: sql:union
  params:
    rule: UNION ALL BY NAME after rename and cast
  lane: online
  query: |
    -- one wide row per (file, row) from the long layout; schema.embedding_match will rename the
    -- columns onto the canonical names before the files are stacked
    SELECT * FROM (PIVOT t ON "column" USING first(value) GROUP BY file, row_id) ORDER BY file, row_id
  after:
  - type_check
checks:
- id: type_from_values
  guard: Two columns are mapped only if their inferred roles agree (numeric to numeric, date to date); a name match
    with a role conflict is listed, not applied.
- id: unit_consistency
  guard: Mapped measures with a ten-fold or larger difference in median are flagged as a probable unit mismatch
    before union.
- id: rows_listed_not_deleted
  guard: Every column that maps to nothing is listed per file; the union never silently drops a column.
- id: fanout_join
  guard: A source column maps to at most one target; ties are shown for review with both confidences.
- id: control_total_tie_out
  guard: The union's row count equals the sum of the files' row counts, and the check is in the report.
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
  generator: avaloka.skills.datasets.schema_mapping:dataset
  seed: 20261129
  planted_truth:
  - id: mapping
    kind: value
    description: 'planted mapping = {"quantity": ["qty", "quantity", "units_sold"], "order_date": ["date", "order_date",
      "dt"], "revenue": ["revenue", "sales_value", "amount_gbp"], "sku": ["sku", "product_id", "item"]}'
  - id: files
    kind: value
    description: planted files = 3
questions:
- Combine these ten regional sales exports into one table.
- Which columns in the three inventory files mean the same thing?
- Is `amount` in file B the same unit as `revenue` in file A?
references:
- schema matching
- data integration
- schema evolution
---
## Use when

Several files hold the same kind of rows under different column names or types:
"Ten regional sales files, one question", "Three suppliers' inventory in three
layouts." Not for matching *rows* to each other (use `entity_resolution`), not for
checking one file against its agreed schema (use `data_contract_checks`).

## Clarify first

- Which file's schema is the target, or whether a new canonical one is wanted.
- Known synonyms (qty = quantity) and known unit differences (GBP vs pence).
- Whether unmapped columns should be kept as nulls or dropped.

## Method

1. `recipe:profile` every file.
2. Name matching: normalised equality and a synonym list, in SQL.
3. Value matching on a 200-row sample with `schema.embedding_match` (planned) for
   the columns names did not settle.
4. `avaloka.stats.infer_role` on both sides of every candidate mapping.
5. `UNION ALL BY NAME` after rename and cast, with the row-count check.

## Statistical guards

See `checks`: roles must agree; unit mismatches flagged by median ratio; unmapped
columns listed; one target per source; row count preserved.

## Report

Headline: "<k> of <n> columns mapped across <files> files with confidence ≥ 0.8;
<u> unmapped; <f> unit flags." Then the mapping table (source, target, confidence,
evidence), the unmapped and unit-flag tables, and caveats.
