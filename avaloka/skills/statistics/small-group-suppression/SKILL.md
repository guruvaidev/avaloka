---
name: small-group-suppression
version: '1.0'
status: ready
description: Publish a breakdown of people data without exposing individuals, by suppressing cells under a minimum
  count and the complementary cells that would let a total reveal them.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 97
- 52
roles:
  required:
  - role: dimension
    hints:
    - team
    - department
    - location
    - tenure_band
    - grade
    - age_band
    - gender
    - level
    - region
    many: true
  optional:
  - role: outcome
    hints:
    - left
    - attrited
    - promoted
    - flagged
  - role: unit_id
    hints:
    - employee_id
    - patient_id
    - person_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: pii
  uses: primitive:app.pii.scan_dataframe
  lane: online
  after:
  - profile
- id: cell_counts
  uses: sql:cell_counts
  params:
    aggregates:
    - count
    - sum_of_target
    by:
    - dimension
    - dimension_2
  lane: online
  query: 'SELECT {dimension}, tenure_band, count(*) AS n, sum(CAST({outcome} AS INTEGER)) AS numerator

    FROM t GROUP BY 1, 2

    '
  after:
  - pii
- id: primary_suppression
  uses: sql:primary_suppression
  params:
    k: 5
  lane: online
  query: "SELECT {dimension}, tenure_band, n, numerator,\n       n < 5 AS suppressed\nFROM cell_counts\n"
  after:
  - cell_counts
- id: complementary_suppression
  uses: sql:complementary_suppression
  params:
    rule: at_least_two_suppressed_per_marginal
  lane: online
  query: "SELECT {dimension}, tenure_band, n, suppressed OR (\n         (count(*) FILTER (WHERE suppressed) OVER\
    \ (PARTITION BY {dimension}) = 1\n          OR count(*) FILTER (WHERE suppressed) OVER (PARTITION BY tenure_band)\
    \ = 1)\n         AND n = min(n) FILTER (WHERE NOT suppressed) OVER (PARTITION BY {dimension})) AS suppressed\n\
    FROM primary_suppression\n"
  after:
  - primary_suppression
- id: rounding
  uses: sql:rounding
  params:
    totals_base: 5
  lane: online
  query: 'SELECT {dimension}, round(sum(n) / 5.0) * 5 AS total_rounded_to_5

    FROM cell_counts GROUP BY 1

    '
  after:
  - complementary_suppression
checks:
- id: small_cell_suppression
  guard: Any cell with fewer than k people (k = 5 by default, raised on request, never lowered below 5) is suppressed;
    the count is replaced by a marker, not by zero. The output never includes an id, name or free-text column; the
    PII scan runs first and its findings are listed. The report states k, how many cells were suppressed primarily
    and complementarily, and what share of people they cover.
- id: complementary_suppression
  guard: In every row and column that contains a suppressed cell at least two cells are suppressed, so a published
    marginal total cannot recover the hidden one by subtraction. A rate (attrition, promotion) is suppressed whenever
    its count cell is, and also when the numerator is below k, because 2 of 40 identifies two people. Row and column
    totals are rounded to a base of 5 so differences between published totals do not reconstruct suppressed cells.
outputs:
- table
- metric
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.small_group_suppression:dataset
  seed: 20261129
  planted_truth:
  - id: k
    kind: value
    description: planted k = 5
  - id: primary_suppressed
    kind: value
    description: planted primary_suppressed = 4
  - id: complementary_suppressed
    kind: value
    description: planted complementary_suppressed = 2
  - id: min_published_cell
    kind: value
    description: planted min_published_cell = 5
  public:
  - name: UCI Adult
    url: https://archive.ics.uci.edu/dataset/2/adult
    spdx: CC-BY-4.0
    attribution: Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20
questions:
- Attrition by team and tenure band, safe to share with managers.
- Promotion rates by grade and gender for the diversity report.
- Patients by ward and age band for the quarterly review.
references:
- disclosure control
- k-anonymity
- data privacy
---
## Use when

Any table about people is about to leave the analysis: attrition by team and tenure,
promotions by grade and gender, patients by ward and age band. Pair it with
`attrition_drivers`, `tenure_cohorts` and the healthcare skills, which call it before
publishing. Not a substitute for de-identifying the source rows (see `pii_detection`).

## Clarify first

- The minimum cell size k, if the organisation has a rule above 5.
- Which two dimensions make the table, and whether a rate is published with the count.
- Whether totals must be exact (then more cells are suppressed) or may be rounded.

## Method

1. PII scan; drop identifying columns from the output.
2. Count (and, if asked, numerator) per cell of dimension × dimension.
3. Primary suppression of cells under k and of rates whose numerator is under k.
4. Complementary suppression: in each row and column with one suppressed cell, suppress
   the next-smallest cell until there are at least two.
5. Round marginal totals to base 5.
6. Log every suppressed cell with its reason.

## Statistical guards

See `checks`: k ≥ 5; two suppressed per affected marginal; rates follow counts; totals
rounded; no ids; suppression disclosed.

## Report

The breakdown with suppressed cells marked, the suppression log, and a headline that
names k and the number of cells hidden. Caveats: whether rounding was applied and which
rows lost most of their detail.
