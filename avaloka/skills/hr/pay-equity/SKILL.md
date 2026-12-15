---
name: pay-equity
version: '1.0'
status: ready
description: Measure a pay gap between two groups before and after adjusting for level, tenure, location and job
  family, on log pay with robust errors, and report the unexplained gap with its interval and the share the controls
  account for.
domain: hr
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 97
roles:
  required:
  - role: measure
    hints:
    - base_pay
    - salary
    - annual_pay
    - total_comp
  - role: arm
    hints:
    - group
    - gender
    - cohort_flag
    - comparison_group
  - role: dimension
    hints:
    - level
    - grade
    - job_family
    - location
    - department
  optional:
  - role: tenure
    hints:
    - tenure_years
    - tenure_months
  - role: unit_id
    hints:
    - employee_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: pii
  uses: primitive:app.pii.scan_dataframe
  lane: online
  after:
  - profile
- id: raw_gap
  uses: sql:raw_gap
  params:
    statistic: mean_log_pay_difference
    by: arm
  lane: online
  query: |
    SELECT {arm} AS "group", count(*) AS n, avg(ln({measure})) AS mean_log_pay, stddev_samp(ln({measure})) AS sd_log_pay
    FROM t
    WHERE {measure} > 0
    GROUP BY 1
    ORDER BY 1
  after:
  - pii
- id: cell_sizes
  uses: sql:cell_sizes
  params:
    by:
    - arm
    - level
    - job_family
    suppress_below: 5
  lane: online
  query: |
    -- level and job_family are the columns bound to {dimension} (many)
    SELECT {arm} AS "group", level, job_family,
           CASE WHEN count(*) >= 5 THEN count(*) END AS n   -- cells under 5 are blanked
    FROM t
    GROUP BY 1, 2, 3
    ORDER BY 1, 2, 3
  after:
  - raw_gap
- id: adjusted
  uses: primitive:statsmodels.OLS
  params:
    y: log_pay
    controls:
    - level
    - tenure
    - location
    - job_family
    cov: HC3
  lane: online
  after:
  - cell_sizes
- id: decomposition
  uses: sql:decomposition
  params:
    explained: raw - adjusted
  lane: online
  query: |
    -- the raw gap and a within-cell gap (level x job_family x location, cells with both groups), both in log-pay
    -- percent; the regression step reports the model-adjusted gap with its interval beside these
    WITH cells AS (
      SELECT level, job_family, location, {arm} AS grp, count(*) AS n, avg(ln({measure})) AS mean_log_pay
      FROM t WHERE {measure} > 0 GROUP BY 1, 2, 3, 4
    ),
    paired AS (
      SELECT a.level, a.job_family, a.location, a.n + b.n AS n, a.mean_log_pay - b.mean_log_pay AS gap
      FROM cells a JOIN cells b USING (level, job_family, location)
      WHERE a.grp = (SELECT min({arm}) FROM t) AND b.grp = (SELECT max({arm}) FROM t)
    ),
    raw AS (
      SELECT (avg(ln({measure})) FILTER (WHERE {arm} = (SELECT min({arm}) FROM t))
            - avg(ln({measure})) FILTER (WHERE {arm} = (SELECT max({arm}) FROM t))) * 100 AS raw_gap_pct
      FROM t WHERE {measure} > 0
    )
    SELECT raw.raw_gap_pct,
           sum(gap * n) / sum(n) * 100 AS within_cell_gap_pct,
           raw.raw_gap_pct - sum(gap * n) / sum(n) * 100 AS explained_pct,
           (raw.raw_gap_pct - sum(gap * n) / sum(n) * 100) / NULLIF(raw.raw_gap_pct, 0) AS explained_share,
           count(*) AS cells_compared
    FROM paired, raw
    GROUP BY raw.raw_gap_pct
  after:
  - adjusted
checks:
- id: rank_test_when_skewed
  guard: The dependent variable is the natural log of pay, so the group coefficient reads as a percentage gap; pay
    at or below zero is excluded and counted.
- id: effect_size_reported
  guard: The unadjusted gap and the adjusted gap are always reported together with the share of the raw gap the
    controls explain; neither replaces the other.
- id: leakage_safe_split
  guard: A control that may itself be an outcome of the gap (performance rating, bonus, level when promotion is
    contested) is fitted in a separate model and labelled, never silently included.
- id: small_cell_suppression
  guard: No cell of fewer than 5 employees is shown in any table; group-by-level means are suppressed below that.
- id: clustered_errors
  guard: HC3 standard errors are used and the interval on the adjusted gap is reported; a point gap is never reported
    alone.
- id: causal_wording
  guard: The adjusted gap is reported as "unexplained by the controls", never as discrimination or its absence,
    which this analysis cannot establish.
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
  generator: avaloka.skills.datasets.pay_equity:dataset
  seed: 20261129
  planted_truth:
  - id: raw_gap_pct
    kind: value
    description: planted raw_gap_pct = 12.0
  - id: adjusted_gap_pct
    kind: value
    description: planted adjusted_gap_pct = 3.0
  - id: tolerance_pp
    kind: value
    description: planted tolerance_pp = 1.5
  public:
  - name: UCI Adult
    url: https://archive.ics.uci.edu/dataset/2/adult
    spdx: CC-BY-4.0
    attribution: Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20
questions:
- What is the adjusted pay gap between groups A and B?
- How much of the raw gap is level mix?
- Is the unexplained gap different in sales from engineering?
references:
- pay equity regression
- OLS
- regression diagnostics
- privacy
---
## Use when

The question compares pay between two groups and asks how much of the difference is
explained by job structure: "What is our gender pay gap, raw and adjusted?", "Are
engineers in location B paid less than in A for the same level?". Not for who leaves
(use `attrition_drivers`), not for pay against an external market benchmark.

## Clarify first

- Which pay figure (base, total, annualised; one currency).
- The two groups, and the reference group.
- Which controls are legitimate for this review; a control that could itself be
  affected by the gap is fitted separately and labelled.

## Method

1. `recipe:profile`; PII scan; pay ≤ 0 excluded and counted; pay logged.
2. Raw gap: difference in mean log pay between groups, with its interval.
3. Adjusted gap: OLS of log pay on the group indicator plus level, tenure, location
   and job family, HC3 standard errors.
4. Explained share = (raw − adjusted) / raw.
5. Cell sizes by group × level × job family; cells under 5 suppressed in any table.

## Statistical guards

See `checks`: log pay; both gaps always; outcome-like controls separated; k = 5
suppression; robust errors with an interval; wording limited to "unexplained".

## Report

Headline: "<group> is paid <raw>% less on average; <adjusted>% (95% <lo>–<hi>) after
adjusting for level, tenure, location and job family, so the controls explain <share>%."
The two-gap table, coefficients, a bar chart, and caveats (controls separated, cells
suppressed, what the analysis cannot say).
