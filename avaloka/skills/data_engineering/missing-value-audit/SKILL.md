---
name: missing-value-audit
version: '1.0'
status: ready
description: Say where values are missing, whether the missingness depends on another column (so dropping rows would
  bias the answer), and which "missing-looking" strings are really answers, before any imputation or filter is applied.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 93
roles:
  required:
  - role: measure
    hints:
    - income
    - amount
    - score
    - age
    - tenure
  optional:
  - role: dimension
    hints:
    - segment
    - channel
    - region
    - source
  - role: text
    hints:
    - response
    - answer
    - reason
    - status
steps:
- id: profile
  uses: primitive:avaloka.stats.profile_column
  lane: online
- id: sentinels
  uses: sql:sentinels
  params:
    tokens:
    - N/A
    - None
    - '-'
    - 'null'
    - unknown
    share_floor: 0.05
  lane: online
  query: |
    SELECT value, n, n * 1.0 / total AS share, rank() OVER (ORDER BY n DESC) AS rank
    FROM (SELECT {text} AS value, count(*) AS n, sum(count(*)) OVER () AS total
          FROM t WHERE {text} IS NOT NULL GROUP BY 1)
    WHERE lower(trim(CAST(value AS VARCHAR))) IN ('n/a', 'none', '-', 'null', 'unknown') AND n * 1.0 / total >= 0.05
  after:
  - profile
- id: missing_by_group
  uses: sql:missing_by_group
  params:
    statistic: missing share of the measure per dimension value
  lane: online
  query: |
    SELECT {dimension}, count(*) AS n,
           count(*) FILTER (WHERE {measure} IS NULL) AS missing,
           count(*) FILTER (WHERE {measure} IS NULL) * 1.0 / count(*) AS missing_share
    FROM t GROUP BY 1 ORDER BY 1
  after:
  - sentinels
- id: dependence
  uses: primitive:scipy.stats.chi2_contingency
  params:
    table: missing × dimension
  lane: online
  after:
  - missing_by_group
checks:
- id: missing_share
  guard: A string such as N/A, None or - that reaches at least 5% of a categorical column is reported as a category
    with its count, never recoded to null without the owner's say. Missing-at-random is claimed only when a chi-square
    test of missingness against each candidate dimension has p ≥ 0.05 and every expected cell is at least 5; otherwise
    the dependent dimension and its missing shares are reported. The number of rows that a complete-case filter
    would remove and their share of each group are stated before any analysis drops them.
- id: rows_listed_not_deleted
  guard: Any imputation is named (median by group, carry-forward) with the rows it would touch; nothing is imputed
    inside this skill.
- id: effect_size_reported
  guard: Cramér's V accompanies the chi-square p-value; a tiny V with a tiny p on a large table is reported as negligible
    dependence.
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
  generator: avaloka.skills.datasets.missing_value_audit:dataset
  seed: 20261129
  planted_truth:
  - id: mar_column
    kind: label
    description: planted mar_column = "income"
  - id: depends_on
    kind: label
    description: planted depends_on = "segment"
  - id: high_missing_segment
    kind: label
    description: planted high_missing_segment = "student"
  - id: sentinel_column
    kind: label
    description: planted sentinel_column = "pet"
  - id: sentinel_value
    kind: label
    description: planted sentinel_value = "None"
  - id: sentinel_is_top_category
    kind: label
    description: planted sentinel_is_top_category = true
  public:
  - name: UCI Adult
    url: https://archive.ics.uci.edu/dataset/2/adult
    spdx: CC-BY-4.0
    attribution: Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20
questions:
- Can I just drop the rows with no income?
- Is 'N/A' in the survey a skipped question or an answer?
- Which channel's records are the least complete?
references:
- missing data mechanisms
- imputation
- data quality dimensions
---
## Use when

A column has gaps and the analysis is about to drop or fill them: "How much is
missing and does it matter?", "Is 'None' an answer or a blank?". Not for whole-table
profiling (use `data_profiling_quality`), not for outliers (use `univariate_outliers`).

## Clarify first

- Which strings the source system writes for "no value" versus "the answer is none".
- Whether rows with missing values will be dropped, filled, or carried as a category.
- The dimensions along which missingness could plausibly vary (segment, channel, time).

## Method

1. Profile every column: missing count and share, role.
2. Sentinel audit: for each categorical column, count the tokens that look like missing
   markers; any at ≥ 5% is listed as a category with its rank among the values.
3. Missing share of the measure per value of each candidate dimension.
4. Chi-square on the missing × dimension table (expected cells ≥ 5), with Cramér's V.
5. Complete-case impact: rows a dropna would remove, per group.

## Statistical guards

See `checks`: sentinels are categories until the owner says otherwise; MCAR is a test
result, not a default; the dropna impact is stated first; imputation is proposed, not
done; effect size beside the p-value.

## Report

Headline: "<column> is missing in <share> of rows and depends on <dimension>
(<segment> at <share>, χ² p = <p>, V = <v>); '<token>' is the top answer in <column>,
not a blank." Then the three tables and caveats.
