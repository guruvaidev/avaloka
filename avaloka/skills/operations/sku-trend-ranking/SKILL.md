---
name: sku-trend-ranking
version: '1.0'
status: ready
description: Rank SKUs (or any entities) by the strength of their recent trend, using the slope's t-statistic rather
  than the raw slope, so noisy items do not top the list.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 45
roles:
  required:
  - role: unit_id
    hints:
    - sku
    - product_id
    - item
    - store_id
  - role: measure
    hints:
    - units
    - sales
    - demand
    - revenue
    - quantity
  - role: timestamp
    hints:
    - week
    - date
    - period
  optional:
  - role: dimension
    hints:
    - category
    - region
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: weekly
  uses: sql:weekly
  params:
    aggregate: sum
    by:
    - id
    - week
    drop_incomplete_last_period: true
  lane: online
  query: |
    WITH weeks AS (
      SELECT date_trunc('week', {timestamp}) AS week, count(DISTINCT {timestamp}) AS days_present FROM t GROUP BY 1
    )
    SELECT t.{unit_id} AS sku, date_trunc('week', t.{timestamp}) AS week, sum(t.{measure}) AS units
    FROM t JOIN weeks w ON w.week = date_trunc('week', t.{timestamp})
    WHERE NOT (w.week = (SELECT max(week) FROM weeks) AND w.days_present < 7)   -- drop the incomplete last week
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - profile
- id: trend_each
  uses: recipe:trend
  params:
    per: id
    grain: week
  lane: sampled_online
  after:
  - weekly
- id: slope_se
  uses: primitive:statsmodels.OLS
  params:
    spec: log(units+1) ~ week_index
    per: id
  lane: online
  after:
  - trend_each
- id: rank
  uses: primitive:statsmodels.stats.multitest.multipletests
  params:
    method: fdr_bh
    order_by: t_statistic
  lane: online
  after:
  - slope_se
checks:
- id: min_periods
  guard: A SKU needs at least 8 periods to be ranked; SKUs with fewer are excluded and their number reported.
- id: effect_size_reported
  guard: The ranking key is the slope divided by its standard error (or the BH-adjusted p-value), never the raw
    slope, so a volatile SKU does not outrank a steadily declining one.
- id: incomplete_period_excluded
  guard: The last period is dropped when its end date is after the data's last timestamp, and the drop is stated.
- id: rank_test_when_skewed
  guard: Slopes are on log(units + 1), so a 3% weekly decline means the same for a large and a small SKU; the headline
    quotes the percentage per week.
- id: multiple_testing_control
  guard: When the list is read as "SKUs that are declining", the p-values are Benjamini-Hochberg adjusted across
    all SKUs and the method is printed.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - online
  - sampled_online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.sku_trend_ranking:dataset
  seed: 20261129
  planted_truth:
  - id: declining_skus
    kind: value
    description: planted declining_skus = 20
  - id: weekly_decline
    kind: value
    description: planted weekly_decline = 0.03
  - id: min_recall_top20
    kind: value
    description: planted min_recall_top20 = 18
  - id: max_false_top20
    kind: value
    description: planted max_false_top20 = 2
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which SKUs have the steepest decline this quarter?
- Rank our stores by sales trend over the last 13 weeks.
- Which product lines are growing fastest, and is the growth real or noise?
references:
- trend ranking
- slope estimation
- FDR
- OLS
---
## Use when

Many series, one question about which are moving: "Which 20 SKUs are declining
fastest this quarter?", "Which stores are growing?". Not for a single series (use
`recipe:trend` through `trend_decomposition`), not for a forecast (`demand_forecast`
deep skill), not for stock policy (`inventory_abc_xyz`).

## Clarify first

- The window (the last 13 weeks by default) and the grain.
- Whether "declining" means units or revenue.
- Whether discontinued SKUs (zero for the last 4+ weeks) should be listed separately.

## Method

1. `recipe:profile`; weekly totals per SKU in SQL, the incomplete last week dropped.
2. `recipe:trend` per SKU for the per-series diagnostics.
3. OLS of log(units + 1) on the week index per SKU: slope, standard error, t, p.
4. Benjamini-Hochberg across SKUs; rank by t (most negative first for declines).
5. The top-N table with slope as a percentage per week, t, adjusted p, and the last
   value against the first.

## Statistical guards

See `checks`: a minimum of 8 periods; rank by t not slope; the incomplete period
dropped; log scale for comparability; FDR named.

## Report

Headline: "<n> SKUs are declining at a BH-adjusted 5% level; the steepest, <sku>, loses
<pct>% a week (t = <t>)." Then the ranked table, small-multiple sparklines, and caveats.
