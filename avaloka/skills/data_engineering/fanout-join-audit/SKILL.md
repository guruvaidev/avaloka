---
name: fanout-join-audit
version: '1.0'
status: ready
description: Check a proposed join before any figure is computed over it, measuring how many rows it multiplies
  and by how much it inflates every sum, with the offending keys named.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 49
- 34
roles:
  required:
  - role: key
    hints:
    - product_id
    - customer_id
    - sku
    - account_id
  - role: measure
    hints:
    - amount
    - revenue
    - quantity
    - cost
  optional:
  - role: dimension
    hints:
    - category
    - region
    - segment
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: multiplicity
  uses: sql:multiplicity
  params:
    statistic: count(*) per key on the dimension side; max and the keys above 1
  lane: online
  query: 'SELECT {key}, count(*) AS n FROM t WHERE "table" = ''products''

    GROUP BY 1 HAVING count(*) > 1 ORDER BY n DESC

    '
  after:
  - profile
- id: fanout
  uses: sql:fanout
  params:
    statistic: rows after join / rows before, per key and overall
  lane: online
  query: "WITH f AS (SELECT * FROM t WHERE \"table\" = 'order_lines'),\n     d AS (SELECT {key}, {dimension} FROM\
    \ t WHERE \"table\" = 'products')\nSELECT (SELECT count(*) FROM f) AS rows_before,\n       (SELECT count(*)\
    \ FROM f JOIN d USING ({key})) AS rows_after,\n       (SELECT count(*) FROM f JOIN d USING ({key})) * 1.0 /\
    \ (SELECT count(*) FROM f) AS fanout,\n       (SELECT count(*) FROM f WHERE {key} NOT IN (SELECT {key} FROM\
    \ d)) AS unmatched\n"
  after:
  - multiplicity
- id: inflation
  uses: sql:inflation
  params:
    statistic: sum(measure) after join / sum(measure) before
  lane: online
  query: "WITH f AS (SELECT * FROM t WHERE \"table\" = 'order_lines'),\n     d AS (SELECT {key}, {dimension} FROM\
    \ t WHERE \"table\" = 'products')\nSELECT (SELECT sum({measure}) FROM f) AS before,\n       (SELECT sum(f.{measure})\
    \ FROM f JOIN d USING ({key})) AS after,\n       (SELECT sum(f.{measure}) FROM f JOIN d USING ({key})) / (SELECT\
    \ sum({measure}) FROM f) AS inflation\n"
  after:
  - fanout
checks:
- id: fanout_join
  guard: The lookup side must have one row per key; the number of keys with more than one row and the largest multiplicity
    are reported before the join is used. The join's row count divided by the fact row count is reported; a factor
    above 1.0 means duplicated measures and the join is refused for sums until the duplicates are resolved. The
    sum of the measure before and after the join is reported in the measure's unit, so the reader sees the money
    or count that was double-counted. Fact rows with no match (inner join loss) are counted separately from fan-out;
    a left join is the default when a count of unmatched rows is non-zero.
- id: rows_listed_not_deleted
  guard: A deduplication rule (latest effective date, first by id) is proposed with the rows it would keep; nothing
    is deduplicated inside the skill.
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
  generator: avaloka.skills.datasets.fanout_join_audit:dataset
  seed: 20261129
  planted_truth:
  - id: duplicated_keys
    kind: value
    description: planted duplicated_keys = 5
  - id: max_multiplicity
    kind: value
    description: planted max_multiplicity = 3
  - id: fanout_factor_min
    kind: value
    description: planted fanout_factor_min = 1.35
  - id: fanout_factor_max
    kind: value
    description: planted fanout_factor_max = 1.45
  - id: unmatched_fact_rows
    kind: value
    description: planted unmatched_fact_rows = 0
questions:
- Is it safe to sum revenue after joining to the product table?
- Why is the total after the join higher than the raw total?
- Which product ids appear more than once in the dimension?
references:
- join cardinality
- grain
- reconciliation
---
## Use when

A join has been proposed (by a person or by the planner) and a figure will be summed
over it: "Join orders to products and total the revenue by category." Not for finding
which columns join (use `join_key_discovery`), not for source-versus-copy checks
(use `cdc_reconciliation`).

## Clarify first

- Which side is the fact (one row per event) and which is the lookup.
- Whether the lookup is versioned (effective dates), so duplicates are history, not errors.
- The measure that will be summed.

## Method

1. Profile both tables.
2. Multiplicity: rows per key on the lookup side; keys with more than one row and the max.
3. Fan-out: rows after the join / fact rows, overall and for the duplicated keys.
4. Inflation: sum of the measure after / before, in the measure's unit.
5. Unmatched fact rows under an inner join.
6. Propose a deduplication rule for the lookup, with its effect.

## Statistical guards

See `checks`: the lookup must be a key; fan-out above 1.0 refuses sums; inflation in
the measure's unit; unmatched rows counted apart; the fix is a proposal.

## Report

Headline: "The join multiplies <n> fact rows to <m> (×<factor>); <k> lookup keys have
up to <max> rows; <measure> inflates from <before> to <after>." Then the duplicated
keys table and the two figures.
