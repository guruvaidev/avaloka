---
name: join-key-discovery
version: '1.0'
status: ready
description: Find how two tables join when nobody documented it, from each column's uniqueness and from how completely
  one column's values are contained in another's, with decoys rejected by containment, not by name.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 34
- 49
roles:
  required:
  - role: key
    hints:
    - id
    - customer_id
    - customer_ref
    - order_id
    - sku
    - account_no
  optional:
  - role: measure
    hints:
    - amount
    - quantity
    - revenue
steps:
- id: profile_left
  uses: recipe:profile
  lane: online
- id: profile_right
  uses: recipe:profile
  lane: online
  after:
  - profile_left
- id: candidate_keys
  uses: sql:candidate_keys
  params:
    statistic: count(distinct c) / count(c) per column
  lane: online
  query: |
    SELECT "table", column_name,
           count(DISTINCT value) * 1.0 / count(value) AS uniqueness,
           count(*) FILTER (WHERE value IS NULL) * 1.0 / count(*) AS null_share
    FROM (UNPIVOT (SELECT "table", COLUMNS(* EXCLUDE ("table"))::VARCHAR FROM t)
          ON COLUMNS(* EXCLUDE ("table")) INTO NAME column_name VALUE value)
    GROUP BY 1, 2
  after:
  - profile_right
- id: inclusion
  uses: sql:inclusion
  params:
    statistic: distinct values of A found in B / distinct values of A, both directions
  lane: online
  query: |
    -- values compared as text, with a float-read integer ("5162.0") normalised to its integer form
    WITH l AS (SELECT DISTINCT regexp_replace(CAST({key} AS VARCHAR), '\.0$', '') AS v FROM t WHERE "table" = 'orders' AND {key} IS NOT NULL),
         r AS (SELECT DISTINCT regexp_replace(CAST(id AS VARCHAR), '\.0$', '') AS v FROM t WHERE "table" = 'customers' AND id IS NOT NULL)
    SELECT (SELECT count(*) FROM l WHERE v IN (SELECT v FROM r)) * 1.0 / (SELECT count(*) FROM l) AS inclusion_left_in_right,
           (SELECT count(*) FROM r WHERE v IN (SELECT v FROM l)) * 1.0 / (SELECT count(*) FROM r) AS inclusion_right_in_left
  after:
  - candidate_keys
checks:
- id: fanout_join
  guard: A pair is proposed only when at least 0.98 of the left column's distinct values exist in the right column;
    a column name match never promotes a pair below that. The right column has a uniqueness ratio of at least 0.99
    on non-null rows, else the join fans out and the pair is reported as many-to-many, not as a key. Every rejected
    pair with inclusion above 0.5 is listed with its inclusion so a reader can see why it lost. When no single right
    column is unique, pairs of columns are tried as a composite key and reported as such; three or more columns
    is an ask.
- id: type_from_values
  guard: Both columns are compared as text after trimming; a pair whose raw dtypes differ (int vs text) is reported
    with that cast made explicit.
- id: missing_share
  guard: The share of left rows with a null key is reported; those rows cannot join and are not counted as mismatches.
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
  generator: avaloka.skills.datasets.join_key_discovery:dataset
  seed: 20261129
  planted_truth:
  - id: left_key
    kind: label
    description: planted left_key = "customer_ref"
  - id: right_key
    kind: label
    description: planted right_key = "id"
  - id: inclusion
    kind: value
    description: planted inclusion = 1.0
  - id: decoy
    kind: label
    description: planted decoy = "region_code"
  - id: decoy_inclusion_max
    kind: value
    description: planted decoy_inclusion_max = 0.7
  - id: composite_key
    kind: set
    description: planted composite_key = ["store_id", "register_no"]
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- How do the orders file and the customer master fit together?
- Which column in the events export matches the account table?
- Can these three supplier files be joined to the inventory list?
references:
- inclusion dependencies
- key discovery
- join cardinality
---
## Use when

Two files or tables must be analysed together and the join column is not stated:
"Ten regional sales files and a customer master" or "orders in one database, events
in another". Not for checking a join someone already chose (use `fanout_join_audit`),
not for matching rows that have no shared key at all (planned: `entity_resolution`).

## Clarify first

- Which table is the "many" side (facts) and which is the lookup, if both look like facts.
- Whether an obvious name match (`customer_id` on both sides) is known to be wrong.
- Whether ids were re-issued across systems, so equal values may not mean equal entities.

## Method

1. Profile both tables for roles, nulls and distinct counts.
2. For every column on each side: uniqueness ratio (distinct / non-null rows).
3. For every left × right pair of id-like or text columns with a compatible cast:
   inclusion = share of the left column's distinct values found in the right column.
4. Keep pairs with inclusion ≥ 0.98 whose right column is unique (≥ 0.99); when none,
   try two-column composites on the right.
5. Tie-break equal pairs by shared name tokens; list the rejected pairs with their inclusion.

## Statistical guards

The `checks` list is the contract: containment decides, names only tie-break; the
right side must be a key or the pair is many-to-many; casts are explicit; decoys are
shown with their numbers; composites are tried before giving up; null keys are counted
separately from mismatches.

## Report

Headline: "<left>.<col> joins <right>.<col> (inclusion <share>, right side unique);
<n> left rows have no match." Then the candidate table, the rejected table, and
caveats (casts, composite keys, null share).
