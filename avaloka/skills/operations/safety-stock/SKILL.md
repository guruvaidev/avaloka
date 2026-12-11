---
name: safety-stock
version: '1.0'
status: ready
description: Compute safety stock and reorder point per SKU from demand and lead-time variability at a stated cycle
  service level, after checking the demand shape the formula assumes.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 47
roles:
  required:
  - role: unit_id
    hints:
    - sku
    - item_id
    - part_number
  - role: measure
    hints:
    - units
    - demand
    - quantity
  - role: timestamp
    hints:
    - date
    - week
    - period
  optional:
  - role: lead_time
    hints:
    - lead_time_days
    - lead_time
    - lt
  - role: dimension
    hints:
    - supplier
    - warehouse
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: demand_stats
  uses: sql:demand_stats
  params:
    aggregates:
    - mean
    - stddev
    - skew
    by: id
    grain: period
  lane: online
  query: |
    WITH span AS (
      SELECT {unit_id} AS sku, min({timestamp}) AS first_day, max({timestamp}) AS last_day FROM t GROUP BY 1
    ),
    grid AS (
      SELECT sku, unnest(generate_series(first_day, last_day, INTERVAL 1 DAY)) AS period FROM span
    ),
    daily AS (
      SELECT g.sku, g.period, COALESCE(sum(t.{measure}), 0) AS units
      FROM grid g LEFT JOIN t ON t.{unit_id} = g.sku AND t.{timestamp} = g.period
      GROUP BY 1, 2
    )
    SELECT sku, avg(units) AS d, stddev_samp(units) AS sd_d, skewness(units) AS skew,
           avg(CASE WHEN units = 0 THEN 1 ELSE 0 END) AS zero_share, count(*) AS periods
    FROM daily
    GROUP BY 1
  after:
  - profile
- id: lead_time_stats
  uses: sql:lead_time_stats
  params:
    aggregates:
    - mean
    - stddev
    by: id
  lane: online
  query: |
    SELECT {unit_id} AS sku, avg({lead_time}) AS l, stddev_samp({lead_time}) AS sd_l, count({lead_time}) AS deliveries
    FROM t
    WHERE {lead_time} IS NOT NULL
    GROUP BY 1
  after:
  - demand_stats
- id: shape
  uses: primitive:scipy.stats.skew
  params:
    threshold: 1.0
  lane: online
  after:
  - lead_time_stats
- id: z_value
  uses: primitive:scipy.stats.norm
  params:
    service_level: 0.95
  lane: online
  after:
  - shape
- id: formula
  uses: sql:formula
  params:
    ss: z*sqrt(L*sd_d^2 + d^2*sd_L^2)
    rop: d*L + ss
  lane: online
  query: |
    SELECT d.sku, d.d, d.sd_d, l.l, l.sd_l,
           1.6449 * sqrt(l.l * power(d.sd_d, 2) + power(d.d, 2) * power(l.sd_l, 2)) AS safety_stock,   -- z for a 95% cycle service level
           d.d * l.l + 1.6449 * sqrt(l.l * power(d.sd_d, 2) + power(d.d, 2) * power(l.sd_l, 2)) AS reorder_point,
           CASE WHEN power(d.d, 2) * power(l.sd_l, 2) > l.l * power(d.sd_d, 2) THEN 'lead_time' ELSE 'demand' END AS dominant_term
    FROM demand_stats d JOIN lead_time_stats l USING (sku)
    ORDER BY safety_stock DESC
  after:
  - z_value
checks:
- id: normality_at_scale
  guard: Per-SKU demand skew is computed; a SKU with skew above 1 or more than 30% zero periods is flagged and sent
    to intermittent_demand instead of this formula.
- id: scope_limit_stated
  guard: Lead-time variance is included whenever a lead-time column exists; when it is absent the report says the
    figure assumes a fixed lead time.
- id: declared_before_running
  guard: The service level is the cycle service level (probability of no stock-out per cycle), stated as such; fill
    rate is not the same and is not claimed.
- id: unit_consistency
  guard: Lead time is converted to the demand period unit (days to weeks, for example) before the formula; the unit
    is printed.
- id: min_periods
  guard: A SKU with fewer than 12 demand periods gets no figure; it is listed as insufficient history.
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
  generator: avaloka.skills.datasets.safety_stock:dataset
  seed: 20261129
  planted_truth:
  - id: service_level
    kind: value
    description: planted service_level = 0.95
  - id: named_skus
    kind: set
    description: planted named_skus = ["SKU001", "SKU002", "SKU003"]
  - id: tolerance
    kind: value
    description: planted tolerance = 0.1
  - id: lead_time_dominated_sku
    kind: label
    description: planted lead_time_dominated_sku = "SKU003"
questions:
- What safety stock should we hold for each part at 95% service?
- Which items' buffers are driven by supplier lead-time variability rather than demand?
- What are the reorder points for the top 20 SKUs?
references:
- safety stock
- service level
- lead time
- variability
---
## Use when

The question is how much buffer to hold: "What safety stock do we need per SKU at a
95% service level?", "Where is the reorder point?". Not for which items matter
(`inventory_abc_xyz`), not for the demand forecast itself (the `demand_forecast` deep
skill), not for spiky, mostly-zero demand (`intermittent_demand`).

## Clarify first

- The service level and that it is a cycle service level.
- Where lead times come from (a column per order, or one figure per supplier).
- The review period, and whether the formula is for continuous or periodic review.

## Method

1. `recipe:profile` for the id, demand and time columns.
2. Per-SKU demand mean and standard deviation per period, with zero periods filled in.
3. Per-SKU lead-time mean and standard deviation, converted to the demand period unit.
4. Shape check: skew and zero share per SKU.
5. z from the normal quantile at the service level; SS = z · sqrt(L·σd² + d²·σL²);
   ROP = d·L + SS.
6. For each SKU, which term dominates the variance (demand or lead time).

## Statistical guards

See `checks`: demand shape before the formula; both variance terms; the service
level is defined; one period unit; a minimum history.

## Report

Headline: "At a <sl> cycle service level, <k> SKUs need <total> units of safety
stock; <sku> is dominated by lead-time variability." Then the per-SKU table (d, σd,
L, σL, SS, ROP, dominant term), a bar chart of SS, and caveats.
