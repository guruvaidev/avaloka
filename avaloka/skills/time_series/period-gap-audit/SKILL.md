---
name: period-gap-audit
version: '1.0'
status: ready
description: Infer a series' grain from the spacing of its dates, list the periods with no rows and flag a partial
  last period, before any trend or growth rate is computed on it.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 30
roles:
  required:
  - role: timestamp
    hints:
    - date
    - week
    - month
    - created_at
  optional:
  - role: measure
    hints:
    - pipeline_value
    - amount
    - units
  - role: dimension
    hints:
    - region
    - source
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: grain
  uses: sql:grain
  params:
    method: modal_spacing_of_distinct_dates
  lane: online
  query: "SELECT mode(spacing) AS grain_days FROM (\n  SELECT date_diff('day', lag(d) OVER (ORDER BY d), d) AS spacing\n\
    \  FROM (SELECT DISTINCT CAST({timestamp} AS DATE) AS d FROM t)) WHERE spacing IS NOT NULL\n"
  after:
  - profile
- id: gaps
  uses: sql:gaps
  params:
    expected: generate_series(min
    max: null
    grain): null
  lane: online
  query: "SELECT expected FROM (\n  SELECT unnest(generate_series(min(CAST({timestamp} AS DATE)), max(CAST({timestamp}\
    \ AS DATE)), INTERVAL 7 DAY)) AS expected FROM t)\nWHERE expected NOT IN (SELECT DISTINCT date_trunc('week',\
    \ CAST({timestamp} AS DATE)) FROM t)\n"
  after:
  - grain
- id: partial_last
  uses: sql:partial_last
  params:
    rule: rows_under_half_median_per_period
  lane: online
  query: 'WITH per AS (SELECT date_trunc(''week'', CAST({timestamp} AS DATE)) AS period, count(*) AS rows FROM t
    GROUP BY 1)

    SELECT period, rows, rows < 0.5 * median(rows) OVER () AS partial

    FROM per ORDER BY period DESC LIMIT 1

    '
  after:
  - gaps
- id: trend_gate
  uses: recipe:trend
  params:
    gate: period_gaps
  lane: online
  after:
  - partial_last
checks:
- id: period_completeness
  guard: The grain is the modal spacing between distinct period starts; it is never read from a column name. Gaps
    are listed before any trend, growth or comparison is reported on the series, and the downstream report cites
    this audit. More than 5% missing periods makes the series unfit for trend without a stated fill; the share is
    reported. A missing period is "no rows", which for event data may mean zero; the report states which reading
    was taken and why.
- id: incomplete_period_excluded
  guard: A last period with fewer rows than half the median per period is excluded from growth rates and marked
    partial.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.period_gap_audit:dataset
  seed: 20261129
  planted_truth:
  - id: gap_periods
    kind: set
    description: planted gap_periods = ["2024-05-06", "2024-11-18", "2025-03-03"]
  - id: partial_last_period
    kind: label
    description: planted partial_last_period = true
  - id: grain
    kind: label
    description: planted grain = "week"
questions:
- Is the weekly pipeline export complete?
- Which months are missing from the sales history?
- Can I trust the last data point?
references:
- time-series completeness
- data quality dimensions
---
## Use when

Any series question, first: "Weekly pipeline for two years" means little if three
weeks are missing from the export and the last week has one day. Also when an
export looks thin: "Are we missing weeks?". Runs ahead of `trend_decomposition`,
`yoy_seasonal_comparison` and `forecast_with_intervals`.

## Clarify first

- Whether absent periods mean zero activity or a missing extract.
- The week start convention (Monday here) if weekly.

## Method

1. Distinct period starts at the inferred grain; modal spacing gives the grain.
2. Expected periods from min to max; set difference gives the gaps.
3. Rows per period; a last period under half the median is partial.
4. `recipe:trend` runs with its period_gaps gate for the downstream series.

## Statistical guards

See `checks`: grain from spacing; gaps before trend; partial last excluded; the 5%
threshold; zero versus missing stated.

## Report

Headline: "<n> of <N> <grain>s have no rows (<dates>); the last <grain> is partial
(<rows> of a typical <median>)." Gap table, row-count chart, gap share, caveats.
