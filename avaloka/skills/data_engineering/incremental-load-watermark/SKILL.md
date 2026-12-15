---
name: incremental-load-watermark
version: '1.0'
status: ready
description: Check an incremental load against its source — late-arriving rows below the watermark, duplicates from
  a replay, rows the target never received — and prove the merge is idempotent.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 33
- 62
roles:
  required:
  - role: key
    hints:
    - id
    - event_id
    - order_id
    - primary_key
  - role: timestamp
    hints:
    - updated_at
    - modified_at
    - event_time
    - loaded_at
  optional:
  - role: measure
    hints:
    - amount
    - value
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: watermark
  uses: sql:watermark
  params:
    rule: max(updated_at) in target
  lane: online
  query: 'SELECT max({timestamp}) AS watermark FROM t WHERE "table" = ''target''

    '
  after:
  - profile
- id: late_arrivals
  uses: sql:late_arrivals
  params:
    rule: source rows with updated_at <= watermark and key not in target
  lane: online
  query: "SELECT s.{key}, s.{timestamp}, s.{measure}\nFROM t s WHERE s.\"table\" = 'source'\n  AND s.{timestamp}\
    \ <= (SELECT max({timestamp}) FROM t WHERE \"table\" = 'target')\n  AND s.{key} NOT IN (SELECT {key} FROM t\
    \ WHERE \"table\" = 'target')\n"
  after:
  - watermark
- id: replay_duplicates
  uses: sql:replay_duplicates
  params:
    rule: source keys with count(*) > 1
  lane: online
  query: 'SELECT {key}, count(*) AS n, max({timestamp}) AS latest

    FROM t WHERE "table" = ''source'' GROUP BY 1 HAVING count(*) > 1

    '
  after:
  - late_arrivals
- id: merge_simulation
  uses: sql:merge_simulation
  params:
    rule: insert-or-replace by key; run twice; compare counts
  lane: online
  query: "WITH merged AS (\n  SELECT {key}, arg_max({measure}, {timestamp}) AS {measure}, max({timestamp}) AS {timestamp}\n\
    \  FROM t GROUP BY {key})\nSELECT count(*) AS rows_after_merge, count(DISTINCT {key}) AS distinct_keys FROM\
    \ merged\n"
  after:
  - replay_duplicates
checks:
- id: as_of_date
  guard: The watermark is the maximum timestamp already in the target, never the wall clock or the last run time.
- id: rows_listed_not_deleted
  guard: Rows at or below the watermark that the target lacks are counted and listed; they are the reason a pure
    "greater than watermark" filter loses data.
- id: duplicates
  guard: The filter is "greater than or equal" and duplicates are resolved by key, because rows sharing the watermark
    timestamp are otherwise skipped on the next run. Running the merge twice must leave the target row count equal
    to the number of distinct keys; a difference is a failed guard. When a key appears more than once, the row with
    the latest updated_at wins and the rule is in the report.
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
  generator: avaloka.skills.datasets.incremental_load_watermark:dataset
  seed: 20261129
  planted_truth:
  - id: late_arrivals
    kind: value
    description: planted late_arrivals = 25
  - id: replayed_keys
    kind: value
    description: planted replayed_keys = 40
  - id: distinct_keys
    kind: value
    description: planted distinct_keys = 1200
  - id: target_rows_before
    kind: value
    description: planted target_rows_before = 1000
questions:
- Did the nightly load miss any orders updated before the cut-off?
- If I rerun this week's load, will it duplicate rows?
- How many rows in the feed are repeats of keys we already have?
references:
- incremental ETL
- idempotent loads
- change data capture
---
## Use when

A table is refreshed by appending what changed since the last run and the counts
drift: "Why is the daily load missing rows?", "The rerun doubled yesterday's
orders." Not for comparing two full copies of a table (use `cdc_reconciliation`),
not for history tables with validity dates (use `scd_history_tracking`).

## Clarify first

- Which column is the key and which the change timestamp.
- Whether the source timestamp is set by the source system or by the extractor.
- Whether a replayed key should be replaced (upsert) or appended.

## Method

1. `recipe:profile` both source and target.
2. The watermark: `max(updated_at)` in the target.
3. Late arrivals: source rows with `updated_at <= watermark` whose key is not in
   the target.
4. Replay duplicates: source keys appearing more than once; the latest wins.
5. Merge simulation: insert-or-replace by key, run twice; the row count after each
   run must equal the distinct key count.

## Statistical guards

See `checks`: the watermark comes from the target; late arrivals are counted and
listed; `>=` at the boundary with key dedup; idempotency is proven by running the
merge twice; the last-writer rule is stated.

## Report

Headline: "<late> late-arriving rows below the watermark <ts>; <dup> replayed keys;
merge is idempotent (<n> rows after run 1 and run 2 = <k> distinct keys)." Then the
tables and the before/after figure.
