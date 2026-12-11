---
name: scd-history-tracking
version: '1.0'
status: ready
description: Audit a type-2 history table — overlapping validity windows, gaps, keys with no current row — so point-in-time
  joins return exactly one version per key.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 94
- 95
roles:
  required:
  - role: key
    hints:
    - customer_id
    - product_id
    - business_key
    - natural_key
  - role: timestamp
    hints:
    - valid_from
    - effective_from
    - start_date
    - valid_to
    - effective_to
    - end_date
    many: true
  optional:
  - role: dimension
    hints:
    - is_current
    - current_flag
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: windows
  uses: sql:windows
  params:
    order: key, valid_from
    lag: previous valid_to per key
  lane: online
  query: |
    SELECT {key}, valid_from, valid_to,
           lag(valid_to) OVER (PARTITION BY {key} ORDER BY valid_from) AS previous_valid_to
    FROM t
  after:
  - profile
- id: overlaps
  uses: sql:overlaps
  params:
    rule: valid_from < previous valid_to
  lane: online
  query: |
    SELECT DISTINCT {key} FROM (
      SELECT {key}, valid_from, lag(valid_to) OVER (PARTITION BY {key} ORDER BY valid_from) AS prev_to FROM t)
    WHERE valid_from < prev_to
    UNION
    SELECT {key} FROM t WHERE valid_to IS NULL GROUP BY 1 HAVING count(*) > 1
  after:
  - windows
- id: gaps
  uses: sql:gaps
  params:
    rule: valid_from > previous valid_to
  lane: online
  query: |
    SELECT DISTINCT {key} FROM (
      SELECT {key}, valid_from, lag(valid_to) OVER (PARTITION BY {key} ORDER BY valid_from) AS prev_to FROM t)
    WHERE prev_to IS NOT NULL AND valid_from > prev_to
  after:
  - overlaps
- id: no_current
  uses: sql:no_current
  params:
    rule: max(valid_to) per key is not open-ended
  lane: online
  query: |
    SELECT {key} FROM t GROUP BY 1
    HAVING count(*) FILTER (WHERE valid_to IS NULL OR valid_to >= TIMESTAMP '2200-01-01') = 0
  after:
  - gaps
- id: point_in_time
  uses: sql:point_in_time
  params:
    rule: count of versions valid at a sampled date per key must be 1
  lane: online
  query: |
    SELECT {key}, count(*) AS versions_valid
    FROM t WHERE valid_from <= CAST($as_of AS TIMESTAMP)
      AND coalesce(valid_to, TIMESTAMP '2200-01-01') > CAST($as_of AS TIMESTAMP)
    GROUP BY 1 HAVING count(*) <> 1
  after:
  - no_current
checks:
- id: unit_consistency
  guard: The open-ended marker (NULL or 9999-12-31) is detected from the data and stated; both are treated as open,
    and a mix is reported. Windows are compared as half-open intervals [valid_from, valid_to) so a version ending
    on the day the next begins is neither an overlap nor a gap.
- id: duplicates
  guard: A key with more than one open-ended row is an overlap, reported separately from in-history overlaps. The
    one-version-per-key-per-date rule is checked on at least three sampled dates, and the dates are in the report.
- id: period_completeness
  guard: A gap is reported only when a later version exists; a key whose last version closed is a no-current-row
    finding, not a gap.
- id: rows_listed_not_deleted
  guard: The skill lists offending keys and proposes a fix (close the earlier row); it never rewrites history.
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
  generator: avaloka.skills.datasets.scd_history_tracking:dataset
  seed: 20261129
  planted_truth:
  - id: overlap_keys
    kind: value
    description: planted overlap_keys = 4
  - id: gap_keys
    kind: value
    description: planted gap_keys = 2
  - id: no_current_keys
    kind: value
    description: planted no_current_keys = 3
  - id: keys
    kind: value
    description: planted keys = 120
questions:
- Which customers have two current records in the dimension?
- Do any products have a hole in their price history?
- Can I join this dimension as of 2026-06-30 and get one row per key?
references:
- slowly changing dimensions
- dimensional modelling
- data quality dimensions
---
## Use when

A dimension keeps every version of a record with validity dates and a join or a
"as it was on date X" question returns too many or too few rows: "Why does the
customer join double the revenue?", "Which products have no current price?". Not
for profiling a plain table (use `data_profiling_quality`), not for comparing a
source to its copy (use `cdc_reconciliation`).

## Clarify first

- Which columns are the business key and the validity bounds.
- The open-ended convention (NULL, 9999-12-31, or a current flag).
- Whether a one-day gap between versions is a defect in this system.

## Method

1. `recipe:profile` for the key and the two date columns.
2. SQL window: per key ordered by `valid_from`, the previous row's `valid_to`.
3. Overlaps: `valid_from < previous valid_to`; also keys with two open rows.
4. Gaps: `valid_from > previous valid_to` where a later version exists.
5. No current row: keys whose latest `valid_to` is closed.
6. Point-in-time: for three sampled dates, versions valid per key; any count ≠ 1 is listed.

## Statistical guards

See `checks`: the open-end marker is detected and stated; half-open intervals; two
current rows is an overlap; a gap needs a later version; point-in-time sampled on
three dates; nothing is rewritten.

## Report

Headline: "<k> keys; <o> with overlapping versions, <g> with gaps, <n> with no
current row; point-in-time check <passed/failed> on <dates>." Then the three key
tables with the offending windows, the versions-per-key figure, and caveats.
