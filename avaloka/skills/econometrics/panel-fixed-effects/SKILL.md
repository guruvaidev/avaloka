---
name: panel-fixed-effects
version: '1.0'
status: ready
description: Estimate how a driver moves an outcome within the same units over time, removing each unit's fixed
  level so that stores, plants or accounts are compared with themselves.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 46
- 29
roles:
  required:
  - role: unit_id
    hints:
    - plant
    - store_id
    - account_id
    - region
    - unit
  - role: timestamp
    hints:
    - month
    - week
    - period
    - date
  - role: outcome
    hints:
    - defect_rate
    - revenue
    - output
    - cost
  - role: measure
    hints:
    - overtime_hours
    - training_hours
    - headcount
    - price
    - spend
  optional:
  - role: dimension
    hints:
    - shift
    - product_line
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: panel_shape
  uses: sql:panel_shape
  params:
    count:
    - units
    - periods
    - rows_per_unit
  lane: online
  query: |
    SELECT count(DISTINCT {unit_id}) AS units,
           count(DISTINCT {timestamp}) AS periods,
           count(*) * 1.0 / count(DISTINCT {unit_id}) AS rows_per_unit,
           min(c) AS min_periods_per_unit
    FROM t, (SELECT count(*) AS c FROM t GROUP BY {unit_id})
  after:
  - profile
- id: pooled
  uses: primitive:statsmodels.OLS
  params:
    cov: cluster_by_unit
  lane: online
  after:
  - panel_shape
- id: within
  uses: primitive:statsmodels.OLS
  params:
    transform: two_way_demeaned
    cov: cluster_by_unit
  lane: online
  after:
  - pooled
checks:
- id: min_periods
  guard: Units with fewer than 3 periods are dropped and counted; an unbalanced panel is reported as such with the
    range of periods per unit.
- id: robustness_cross_check
  guard: Unit effects and period effects are both removed (two-way within transform); the one-way fit is reported
    when it differs materially. The pooled estimate is shown beside the within estimate; a pooled estimate outside
    the within interval is reported as unit-level confounding, in words.
- id: clustered_errors
  guard: Standard errors are clustered by unit; the cluster count is reported and fewer than 20 clusters is a small_n
    caveat.
- id: collinearity_reported
  guard: A regressor constant within unit cannot be estimated with unit effects; it is dropped with a note rather
    than silently absorbed.
- id: causal_wording
  guard: Within-unit variation is still observational; the report says "within the same unit, higher X goes with",
    never "causes".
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
  generator: avaloka.skills.datasets.panel_fixed_effects:dataset
  seed: 20261129
  planted_truth:
  - id: overtime_coef
    kind: value
    description: planted overtime_coef = 0.4
  - id: training_coef
    kind: value
    description: planted training_coef = -0.2
  - id: pooled_biased
    kind: label
    description: planted pooled_biased = true
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Within each plant, do months with more overtime have higher defect rates?
- Do stores sell more in weeks they discount, compared with their own other weeks?
- Does training hours per month go with fewer incidents at the same site?
references:
- panel data
- fixed effects
- OLS
---
## Use when

The same units are observed over many periods and the question is how a driver
relates to the outcome once each unit's own level is removed: "Across our plants,
does overtime go with defects?". Not for a one-time intervention with a control
group (`difference_in_differences`), not for a single cross-section (`ols_diagnostics`).

## Clarify first

- The unit and the period grain (plant × month, store × week).
- Whether the driver varies within unit over time; if it does not, it cannot be estimated here.
- Whether the panel is balanced or some units joined late.

## Method

1. `recipe:profile`; the panel shape (units, periods, rows per unit) in SQL.
2. Pooled OLS with errors clustered by unit, as the comparison.
3. Two-way within transform (subtract unit and period means), OLS with clustered errors.
4. The two estimates side by side; the gap is the unit-level confounding, stated in words.

## Statistical guards

See `checks`: minimum periods per unit; both effects removed; clustered errors with
the count; pooled versus within comparison; time-constant regressors dropped with a
note; associational wording.

## Report

Headline: "Within the same <unit>, each extra <driver unit> goes with <coef> <outcome
unit> (<interval>); the pooled estimate was <pooled>, so <unit> level explains part of
the raw relationship." Table, per-unit slope chart, cluster figure, caveats.
