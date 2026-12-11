---
name: inventory-abc-xyz
version: '1.0'
status: ready
description: Classify SKUs by annual consumption value (ABC) and by demand variability (XYZ) with stated cutoffs,
  so stocking policy can differ by cell.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 47
- 45
roles:
  required:
  - role: unit_id
    hints:
    - sku
    - item_id
    - part_number
    - product_id
  - role: measure
    hints:
    - units
    - quantity
    - demand
    - qty_sold
  - role: timestamp
    hints:
    - date
    - week
    - period
  optional:
  - role: price
    hints:
    - unit_cost
    - cost
    - price
  - role: dimension
    hints:
    - warehouse
    - category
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
  lane: online
  query: |
    WITH span AS (
      SELECT {unit_id} AS sku, date_trunc('week', min({timestamp})) AS first_week, date_trunc('week', max({timestamp})) AS last_week
      FROM t GROUP BY 1
    ),
    grid AS (
      SELECT sku, unnest(generate_series(first_week, last_week, INTERVAL 1 WEEK)) AS week FROM span
    )
    SELECT g.sku, g.week, COALESCE(sum(t.{measure}), 0) AS units
    FROM grid g LEFT JOIN t ON t.{unit_id} = g.sku AND date_trunc('week', t.{timestamp}) = g.week
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - profile
- id: value
  uses: sql:value
  params:
    value: units_times_unit_cost
    cumulative_share: desc
  lane: online
  query: |
    -- consumption value over each SKU's history (the zero-filled weekly grid), at unit cost not price
    WITH per_sku AS (
      SELECT w.sku, sum(w.units) AS history_units, count(*) AS history_weeks, c.unit_cost
      FROM weekly w JOIN (SELECT {unit_id} AS sku, avg({price}) AS unit_cost FROM t GROUP BY 1) c USING (sku)
      GROUP BY 1, 4
    )
    SELECT sku, history_weeks, history_units * unit_cost AS consumption_value,
           sum(history_units * unit_cost) OVER (ORDER BY history_units * unit_cost DESC)
             / sum(history_units * unit_cost) OVER () AS cumulative_share
    FROM per_sku
    ORDER BY consumption_value DESC
  after:
  - weekly
- id: abc
  uses: sql:abc
  params:
    cutoffs:
    - 0.8
    - 0.95
  lane: online
  query: |
    SELECT v.sku,
           CASE WHEN v.history_weeks < 8 THEN 'new'
                WHEN v.cumulative_share <= 0.80 THEN 'A' WHEN v.cumulative_share <= 0.95 THEN 'B' ELSE 'C' END AS abc,
           CASE WHEN v.history_weeks < 8 THEN 'new'
                WHEN w.cv < 0.5 THEN 'X' WHEN w.cv < 1.0 THEN 'Y' ELSE 'Z' END AS xyz
    FROM value v
    JOIN (SELECT sku, stddev_samp(units) / NULLIF(avg(units), 0) AS cv FROM weekly GROUP BY 1) w USING (sku)
    ORDER BY 1
  after:
  - value
- id: xyz
  uses: primitive:numpy.percentile
  params:
    statistic: coefficient_of_variation
    cutoffs:
    - 0.5
    - 1.0
  lane: online
  after:
  - abc
checks:
- id: unit_consistency
  guard: Consumption value is units × unit cost; selling price is used only when no cost column exists and the substitution
    is stated. The coefficient of variation is computed on weekly totals, never on daily rows, so intermittent SKUs
    are not all pushed into Z.
- id: declared_before_running
  guard: ABC cutoffs (80/95 cumulative share) and XYZ cutoffs (CV 0.5 and 1.0) are printed in the report and may
    be changed by the user.
- id: min_periods
  guard: A SKU with fewer than 8 weeks of history is reported as "new" and left out of the XYZ cell counts.
- id: period_completeness
  guard: Weeks with no sales are zeros, not missing, when the SKU had sales before and after; otherwise the CV is
    understated.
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
  generator: avaloka.skills.datasets.inventory_abc_xyz:dataset
  seed: 20261129
  planted_truth:
  - id: skus
    kind: value
    description: planted skus = 120
  - id: min_correct
    kind: value
    description: planted min_correct = 110
  - id: ax_count
    kind: value
    description: planted ax_count = 10
  - id: cz_count
    kind: value
    description: planted cz_count = 20
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Classify our SKUs into ABC and XYZ.
- Which high-value items have erratic demand?
- How many SKUs are stable enough for automatic reordering?
references:
- ABC/XYZ classification
- variability
- descriptive statistics
---
## Use when

A stock list needs a policy per item, and the question is which items matter by value
and which are hard to predict: "Which SKUs should get weekly counts?", "Where should
safety stock be high?". Not for the stock quantity itself (use `safety_stock`), not
for forecasting (the `demand_forecast` deep skill), not for trend (`sku_trend_ranking`).

## Clarify first

- The cost column; if only price exists, whether to use it as a proxy.
- Whether the classification is per warehouse or across the network.
- The horizon (52 weeks by default) and whether the cutoffs should be changed.

## Method

1. `recipe:profile` for the id, units and time columns.
2. Weekly units per SKU in SQL, with missing weeks filled with zero inside each
   SKU's active span.
3. Consumption value = annual units × unit cost; sort descending; cumulative share;
   A up to 80%, B to 95%, C the rest.
4. CV = standard deviation / mean of weekly units; X below 0.5, Y to 1.0, Z above.
5. A 3 × 3 count table and the per-SKU class list.

## Statistical guards

See `checks`: value from cost; weekly grain for the CV; cutoffs printed; new SKUs
unclassified; zero weeks counted.

## Report

Headline: "<a> A items hold <share>% of value; <ax> are AX (stable, high value) and
<cz> are CZ (erratic, low value)." Then the 3 × 3 table, the SKU list and caveats.
