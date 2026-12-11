---
name: cdc-reconciliation
version: '1.0'
status: ready
description: Prove a replicated or incrementally loaded table matches its source by key, listing rows missing, extra
  and changed, with control totals per partition so the gap is located, not just counted.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 49
roles:
  required:
  - role: key
    hints:
    - id
    - order_id
    - event_id
    - account_id
    - pk
  optional:
  - role: measure
    hints:
    - amount
    - quantity
    - balance
  - role: timestamp
    hints:
    - updated_at
    - event_date
    - load_date
  - role: dimension
    hints:
    - partition
    - region
    - shard
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: key_check
  uses: sql:key_check
  params:
    statistic: duplicate keys on either side
  lane: online
  query: "SELECT side, count(*) FILTER (WHERE {key} IS NULL) AS null_keys,\n       count(*) - count(DISTINCT {key})\
    \ AS duplicate_keys\nFROM t GROUP BY side\n"
  after:
  - profile
- id: anti_joins
  uses: sql:anti_joins
  params:
    statistic: source EXCEPT target keys, target EXCEPT source keys
  lane: online
  query: "SELECT s.{key} FROM t s WHERE s.side = 'source'\n  AND NOT EXISTS (SELECT 1 FROM t g WHERE g.side = 'target'\
    \ AND g.{key} = s.{key})\nUNION ALL BY NAME\nSELECT g.{key} FROM t g WHERE g.side = 'target'\n  AND NOT EXISTS\
    \ (SELECT 1 FROM t s WHERE s.side = 'source' AND s.{key} = g.{key})\n"
  after:
  - key_check
- id: row_hash
  uses: sql:row_hash
  params:
    statistic: md5 of non-key columns, cast to text, nulls as a sentinel
  lane: online
  query: "WITH h AS (\n  SELECT side, {key},\n         md5(concat_ws('|', coalesce(trim(CAST({dimension} AS VARCHAR)),\
    \ '<null>'),\n                            coalesce(CAST(round({measure}, 3) AS VARCHAR), '<null>'))) AS row_hash\n\
    \  FROM t)\nSELECT s.{key} FROM h s JOIN h g ON g.{key} = s.{key} AND g.side = 'target'\nWHERE s.side = 'source'\
    \ AND s.row_hash <> g.row_hash\n"
  after:
  - anti_joins
- id: control_totals
  uses: sql:control_totals
  params:
    statistic: count and sum(measure) per partition, both sides
  lane: online
  query: 'SELECT {dimension} AS partition, side, count(*) AS rows, sum({measure}) AS total

    FROM t GROUP BY 1, 2 ORDER BY 1, 2

    '
  after:
  - row_hash
checks:
- id: duplicates
  guard: The key must be unique on both sides after null keys are set aside; a duplicated key is reported as such
    and no row-level diff is attempted for it.
- id: type_from_values
  guard: Non-key values are compared as trimmed text with nulls mapped to one sentinel, so 1 vs 1.0 and null vs
    empty are reported as type differences, not changes.
- id: control_total_tie_out
  guard: missing + extra + changed is reported next to the raw count difference; the two must reconcile or the report
    says why (duplicates, null keys). Count and measure sums are compared per partition so a reader sees which shard
    or date is off; a total-only match is not a pass.
- id: declared_before_running
  guard: Numeric equality uses an absolute tolerance stated in the report (default 0.005); rows differing within
    it are counted as matched and the count of such rows is disclosed.
- id: rows_listed_not_deleted
  guard: The skill reads both sides and writes nothing; the fix list is a proposal for the owner of the load, never
    applied.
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
  generator: avaloka.skills.datasets.cdc_reconciliation:dataset
  seed: 20261129
  planted_truth:
  - id: missing_in_target
    kind: value
    description: planted missing_in_target = 7
  - id: extra_in_target
    kind: value
    description: planted extra_in_target = 3
  - id: changed
    kind: value
    description: planted changed = 11
  - id: partitions_off
    kind: set
    description: planted partitions_off = ["east"]
questions:
- Does the replicated customer table match production?
- Which orders changed between the two extracts?
- Is the nightly load complete for every region?
references:
- change data capture
- reconciliation
- control totals
---
## Use when

A table is copied, replicated or loaded incrementally and someone asks whether the copy
is right: "Does the warehouse orders table match the operational one?", "Did last
night's load drop anything?". Not for deciding how two tables join (use
`join_key_discovery`), not for duplicate rows within one table (use `duplicate_detection`).

## Clarify first

- The key (or composite key) that identifies a row on both sides.
- Which columns are expected to differ by design (load timestamps, surrogate ids) and
  should be excluded from the hash.
- The partition to report totals by (date, region, shard) and the numeric tolerance.

## Method

1. Profile both sides; set aside null and duplicated keys and count them.
2. Anti-joins by key in both directions: missing in target, extra in target.
3. For keys on both sides, hash the non-key columns (text-cast, trimmed, null sentinel)
   and list rows whose hashes differ, with the first differing column named.
4. Control totals: count and sum of the measure per partition, both sides, with the delta.
5. Reconcile the three buckets to the raw count difference.

## Statistical guards

See `checks`: unique keys first; text-cast comparison with a null sentinel; the buckets
must add up; totals per partition, not only overall; a declared tolerance; read-only.

## Report

Headline: "<n_missing> source rows are missing from the target, <n_extra> target rows
have no source, <n_changed> differ; partition <p> carries the gap." Then the four
tables and caveats (excluded columns, tolerance, duplicate keys set aside).
