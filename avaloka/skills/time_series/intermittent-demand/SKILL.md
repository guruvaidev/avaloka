---
name: intermittent-demand
version: '1.0'
status: ready
description: Classify sparse, zero-heavy demand series as smooth, intermittent, erratic or lumpy from their demand
  interval and size variability, and forecast each as a demand rate per period with Croston's method rather than
  a smoothed point.
domain: time_series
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
  - role: measure
    hints:
    - units
    - quantity
    - demand
    - qty_sold
  - role: timestamp
    hints:
    - week
    - date
    - period
  - role: unit_id
    hints:
    - sku
    - item_id
    - part_number
  optional:
  - role: dimension
    hints:
    - warehouse
    - category
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: per_sku_series
  uses: sql:per_sku_series
  params:
    fill_zero_periods: true
  lane: sampled_online
  query: "WITH grid AS (SELECT a.{unit_id}, b.{timestamp}\n              FROM (SELECT DISTINCT {unit_id} FROM t)\
    \ a CROSS JOIN (SELECT DISTINCT {timestamp} FROM t) b)\nSELECT grid.{unit_id}, grid.{timestamp}, coalesce(sum(t.{measure}),\
    \ 0) AS units\nFROM grid LEFT JOIN t USING ({unit_id}, {timestamp}) GROUP BY 1, 2 ORDER BY 1, 2\n"
  after:
  - profile
- id: adi_cv2
  uses: sql:adi_cv2
  params:
    adi_cut: 1.32
    cv2_cut: 0.49
  lane: sampled_online
  query: "WITH nz AS (SELECT {unit_id}, {timestamp}, {measure} FROM t WHERE {measure} > 0),\n     g AS (SELECT {unit_id},\
    \ count(*) AS n_nonzero, (SELECT count(DISTINCT {timestamp}) FROM t) * 1.0 / count(*) AS adi,\n            \
    \      power(stddev_samp({measure}) / avg({measure}), 2) AS cv2 FROM nz GROUP BY 1)\nSELECT {unit_id}, adi,\
    \ cv2,\n       CASE WHEN adi < 1.32 AND cv2 < 0.49 THEN 'smooth' WHEN adi >= 1.32 AND cv2 < 0.49 THEN 'intermittent'\n\
    \            WHEN adi < 1.32 THEN 'erratic' ELSE 'lumpy' END AS class\nFROM g\n"
  after:
  - per_sku_series
- id: croston
  uses: primitive:statsmodels.tsa.holtwinters.ExponentialSmoothing
  params:
    method: croston
    alpha: 0.1
  lane: sampled_online
  after:
  - adi_cv2
- id: summary
  uses: primitive:pandas.crosstab
  params:
    rows: class
    cols: category
  lane: online
  after:
  - croston
checks:
- id: period_completeness
  guard: Periods with no row are zero demand, not missing, and are filled before computing intervals; the fill count
    is reported.
- id: declared_before_running
  guard: Classes use ADI 1.32 and CV² 0.49; the cutoffs are printed so a reader can move them.
- id: rank_test_when_skewed
  guard: An intermittent or lumpy series is never forecast with ordinary exponential smoothing; it gets a Croston
    demand rate, and the report says why.
- id: scope_limit_stated
  guard: The forecast is a demand rate per period (expected units), framed for a service level, not a point for
    a given week. Lumpy items carry a caveat that any single-period forecast is unreliable and that stock should
    be set from the demand-size distribution.
- id: min_periods
  guard: A series with fewer than two non-zero periods is classed as "new or dead" and not forecast.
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
  generator: avaloka.skills.datasets.intermittent_demand:dataset
  seed: 20261129
  planted_truth:
  - id: class_counts
    kind: value
    description: 'planted class_counts = {"smooth": 10, "intermittent": 10, "erratic": 10, "lumpy": 10}'
  - id: min_correct
    kind: value
    description: planted min_correct = 36
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which spare parts have lumpy demand and how should we stock them?
- What is the expected weekly demand for the long-tail SKUs?
- How many of our items are too sparse to forecast week by week?
references:
- intermittent demand
- Croston
- forecast accuracy
---
## Use when

Many items sell in few periods: spare parts, long-tail SKUs, B2B lines. "Which
SKUs can we forecast at all?", "What stock covers the slow movers?". Not for a
dense single series (`forecast_with_intervals`), and the full SKU demand pipeline
with hierarchy and promotions is the deep `demand_forecast` skill; this one does
the classification and the rate.

## Clarify first

- The period grain (week is usual) and the horizon in periods.
- Whether returns (negative quantities) should be netted or dropped.
- The service level the planner works to, for the stock framing.

## Method

1. One series per id at the grain, zero-filled.
2. ADI (mean gap between non-zero periods) and CV² of non-zero sizes.
3. Class by the two cutoffs; a scatter of items in the four quadrants.
4. Croston (alpha 0.1): smoothed size over smoothed interval, as a rate per period.
5. Summary by class and by category.

## Statistical guards

See `checks`: zeros are demand; cutoffs printed; no plain ETS on sparse series;
rate not point; too-few-non-zero handled; lumpy warning.

## Report

Headline: "<n> items: <a> smooth, <b> intermittent, <c> erratic, <d> lumpy; the
<lumpy count> lumpy items hold <share>% of units." Class table, quadrant chart,
rates table, caveats.
