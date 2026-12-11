---
name: data-profiling-quality
version: '1.0'
status: ready
description: Profile a new table before any analysis — roles, nulls, constants, duplicates, mixed formats — and
  score its quality so the planner knows what the data can and cannot answer.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 17
- 19
- 92
- 93
- 96
roles:
  required:
  - role: unit_id
    hints:
    - id
    - order_id
    - customer_id
    - record_id
  optional:
  - role: timestamp
    hints:
    - date
    - created_at
    - order_date
    - timestamp
  - role: measure
    hints:
    - amount
    - quantity
    - price
    - total
  - role: dimension
    hints:
    - region
    - status
    - category
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: columns
  uses: primitive:avaloka.stats.profile_column
  lane: online
  after:
  - profile
- id: quality
  uses: primitive:avaloka.stats.quality_report
  lane: online
  after:
  - columns
- id: date_formats
  uses: sql:date_formats
  params:
    pattern_groups:
    - iso
    - day_first
    - month_first
    - month_name
  lane: online
  query: "SELECT count(*) FILTER (WHERE regexp_matches(CAST({timestamp} AS VARCHAR), '^\\d{4}-\\d{2}-\\d{2}')) AS\
    \ iso,\n       count(*) FILTER (WHERE regexp_matches(CAST({timestamp} AS VARCHAR), '^\\d{1,2}/\\d{1,2}/\\d{4}'))\
    \ AS slashed,\n       count(*) FILTER (WHERE regexp_matches(CAST({timestamp} AS VARCHAR), '^\\d{1,2} [A-Za-z]{3}'))\
    \ AS month_name,\n       count({timestamp}) AS non_null\nFROM t\n"
  after:
  - quality
- id: id_duplicates
  uses: sql:id_duplicates
  params:
    aggregate: count(*) - count(distinct id)
  lane: online
  query: "SELECT count(*) - count(DISTINCT {unit_id}) AS duplicate_ids,\n       count(*) FILTER (WHERE {unit_id}\
    \ IS NULL) AS null_ids\nFROM t\n"
  after:
  - date_formats
checks:
- id: lane_by_volume
  guard: Null and duplicate counts are computed on the full table in the online lane; in the sampled lane they are
    reported as rates with the sample size, never as counts.
- id: type_from_values
  guard: A column with one distinct non-null value is reported as constant and excluded from every downstream role.
    A date column whose values match more than one format reports the share of each format and is not parsed until
    the convention is confirmed.
- id: missing_share
  guard: The strings N/A, None, Unknown and blank are counted as categories, not nulls, until the user confirms
    they mean missing; both counts are shown.
- id: duplicates
  guard: An id column with repeated values is reported with the repeat count; it is not silently treated as a key.
- id: control_total_tie_out
  guard: The quality score is the sum of the listed issues' penalties and nothing else; every point lost names a
    column or a row count.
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
  generator: avaloka.skills.datasets.data_profiling_quality:dataset
  seed: 20261129
  planted_truth:
  - id: null_column
    kind: label
    description: planted null_column = "ship_date"
  - id: null_share
    kind: value
    description: planted null_share = 0.07
  - id: constant_column
    kind: label
    description: planted constant_column = "country"
  - id: mixed_format_column
    kind: label
    description: planted mixed_format_column = "order_date"
  - id: duplicate_ids
    kind: value
    description: planted duplicate_ids = 3
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Profile this export and tell me what is unusable.
- Which columns have missing values, and how many?
- Is order_id unique in this file?
references:
- data profiling
- data quality dimensions
- missing data mechanisms
---
## Use when

A table is new, or the question is about the table itself: "What is in this file?",
"Can this data answer my question?", "Why does the total not match?". Run it before
any other skill when the profile is not already cached. Not for finding
duplicates among near-identical records (use `duplicate_detection`), not for
checking the table against an agreed contract (use `data_contract_checks`).

## Clarify first

- Which column is the key, when none is unique.
- Whether `N/A`, `None`, blanks and `Unknown` mean missing or are real answers.
- Which date convention the file uses, when more than one format appears.

## Method

1. `recipe:profile` for row count, roles and the time column.
2. `avaloka.stats.profile_column` per column: dtype, role, missing share, distinct
   share, numeric summary or top values.
3. `avaloka.stats.quality_report` for duplicates, constants, high missingness, high
   cardinality and the score.
4. SQL: per date-like column, the share of values matching each format family.
5. SQL: for each candidate key, `count(*) - count(distinct key)`.

## Statistical guards

See `checks`: counts only on a full scan; constants are not features; `N/A` is a
category until told otherwise; mixed date formats block parsing; duplicate ids are
disclosed, not assumed away; the score is a sum of named penalties.

## Report

Headline: "<rows> rows × <cols> columns; quality <score>/100 with <n> issues: <top
three>." Then the column profile table, the issues table (severity, column, kind,
detail) and caveats (sampled lane, unconfirmed conventions).
