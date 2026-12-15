---
name: price-elasticity
version: '1.0'
status: ready
description: Estimate how quantity responds to price across products and periods as a log-log elasticity with product
  and period effects, and say whether a price change would raise or lower revenue.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 1
- 59
- 64
roles:
  required:
  - role: measure
    hints:
    - price
    - unit_price
    - list_price
  - role: outcome
    hints:
    - units
    - quantity
    - orders
    - volume
  - role: unit_id
    hints:
    - sku
    - product_id
    - item
  - role: timestamp
    hints:
    - week
    - month
    - date
  optional:
  - role: dimension
    hints:
    - store
    - region
    - channel
  - role: arm
    hints:
    - price_test
    - experiment
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: positivity
  uses: sql:positivity
  params:
    drop: price <= 0 or units <= 0
    count_dropped: true
  lane: online
  query: |
    SELECT count(*) FILTER (WHERE {measure} <= 0 OR {outcome} <= 0) AS dropped,
           count(*) FILTER (WHERE {measure} > 0 AND {outcome} > 0) AS kept
    FROM t
  after:
  - profile
- id: correlate
  uses: recipe:correlate
  lane: online
  after:
  - positivity
- id: log_log_fe
  uses: primitive:statsmodels.OLS
  params:
    spec: log(units) ~ log(price) + product FE + period FE
    cov: cluster_by_product
  lane: online
  after:
  - correlate
checks:
- id: rows_listed_not_deleted
  guard: Rows with a non-positive price or quantity are dropped before taking logs and the count is reported; more
    than 5% dropped is a data_quality caveat.
- id: clustered_errors
  guard: Product and period fixed effects are always included so the elasticity comes from within-product price
    variation, not from cheap products selling more. Standard errors are clustered by product; the product count
    is reported and under 10 products is a small_n caveat.
- id: causal_wording
  guard: The report asks where the price variation came from; only a randomised price test allows the word "effect",
    otherwise the elasticity is "associated".
- id: effect_size_reported
  guard: The elasticity is classified as elastic (below −1) or inelastic (between −1 and 0) only when its whole
    interval is on one side of −1; otherwise "near unit elastic". The revenue direction of a price rise is stated
    from the classification (elastic lowers revenue, inelastic raises it) and only then.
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
  generator: avaloka.skills.datasets.price_elasticity:dataset
  seed: 20261129
  planted_truth:
  - id: elasticity
    kind: value
    description: planted elasticity = -1.5
  - id: elastic
    kind: label
    description: planted elastic = true
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- What is the price elasticity of our top 20 SKUs?
- Would a 10% increase on the lunch menu reduce orders enough to lose revenue?
- Which product lines are inelastic enough to carry a price rise?
references:
- demand estimation
- elasticity
- fixed effects
---
## Use when

Prices and quantities are observed for products over periods and the question is
how demand responds to price: "If we raise prices 5%, what happens to volume and
revenue?". Not when a cost shifter is available to instrument price
(`instrumental_variables`), not for one product in one period, not for a randomised
price test with arms (`ab_test_readout`, then this skill for the elasticity figure).

## Clarify first

- Whether the price column is the paid price or the list price.
- Where the price variation came from (promotions, tests, cost changes, nothing deliberate).
- The product and period grain; whether to pool all products or report groups.

## Method

1. `recipe:profile`; drop and count non-positive rows in SQL.
2. `recipe:correlate` on log price and log units for the first look.
3. OLS of log units on log price with product and period fixed effects, errors clustered by product.
4. Classify elastic / inelastic from the interval; state the revenue direction.

## Statistical guards

See `checks`: positivity; both fixed effects; product clusters; variation source
asked; interval-based classification; revenue implication only from that.

## Report

Headline: "A 1% price rise is associated with <e>% in units (<interval>) within
product and period; demand is <elastic/inelastic>, so a price rise would <lower/raise>
revenue." Table by product group, scatter, interval figure, caveats including the
source of price variation.
