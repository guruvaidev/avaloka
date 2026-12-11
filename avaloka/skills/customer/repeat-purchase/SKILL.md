---
name: repeat-purchase
version: '1.0'
status: ready
description: Rank products by the share of first-time buyers who buy them again within a window, with a Wilson interval,
  a first-buyer floor, and buyers too recent to have repeated left out.
domain: customer
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 1
- 3
- 58
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - buyer_id
  - role: dimension
    hints:
    - product_id
    - sku
    - product
    - product_line
  - role: timestamp
    hints:
    - order_date
    - purchase_date
  optional:
  - role: measure
    hints:
    - amount
    - quantity
  - role: location
    hints:
    - store
    - region
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: first_purchase
  uses: sql:first_purchase
  params:
    per:
    - id
    - product
    min_date: true
    exclude_after: data_end_minus_window
  lane: online
  query: |
    WITH first AS (
      SELECT {unit_id}, {dimension}, min({timestamp}) AS first_date FROM t GROUP BY 1, 2)
    SELECT * FROM first
    WHERE first_date <= (SELECT max({timestamp}) FROM t) - INTERVAL 60 DAY
  after:
  - profile
- id: repeat_flag
  uses: sql:repeat_flag
  params:
    window_days: 60
    same_product: true
  lane: online
  query: |
    WITH first AS (
      SELECT {unit_id}, {dimension}, min({timestamp}) AS first_date FROM t GROUP BY 1, 2),
    eligible AS (
      SELECT * FROM first WHERE first_date <= (SELECT max({timestamp}) FROM t) - INTERVAL 60 DAY),
    flagged AS (
      SELECT e.{dimension}, e.{unit_id},
             max(CASE WHEN t.{timestamp} > e.first_date
                       AND t.{timestamp} <= e.first_date + INTERVAL 60 DAY THEN 1 ELSE 0 END) AS repeated
      FROM eligible e JOIN t ON t.{unit_id} = e.{unit_id} AND t.{dimension} = e.{dimension}
      GROUP BY 1, 2)
    SELECT {dimension}, count(*) AS first_buyers, sum(repeated) AS repeaters,
           sum(repeated) * 1.0 / count(*) AS repeat_rate
    FROM flagged GROUP BY 1 HAVING count(*) >= 50 ORDER BY repeat_rate DESC
  after:
  - first_purchase
- id: interval
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
    alpha: 0.05
  lane: online
  after:
  - repeat_flag
checks:
- id: right_censoring
  guard: A first purchase within the window of the data's end is excluded because it could not yet have repeated;
    the excluded count is reported.
- id: wilson_not_wald
  guard: Each rate carries a Wilson 95 % interval, never a normal approximation, because rates near 0 or 1 and small
    n are common. Ranking is by the interval's lower bound so a product with ten buyers cannot top the list on a
    lucky point estimate.
- id: min_group_n
  guard: Products with fewer than 50 eligible first buyers are listed as not ranked, with their counts.
- id: declared_before_running
  guard: A repeat is a later purchase of the same product by the same customer within the window; any purchase of
    anything is a different question and is asked. The window (60 days unless asked) and the data end date appear
    in the headline.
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
  generator: avaloka.skills.datasets.repeat_purchase:dataset
  seed: 20261129
  planted_truth:
  - id: top_products
    kind: set
    description: planted top_products = ["P02", "P07"]
  - id: repeat_rate_top
    kind: value
    description: planted repeat_rate_top = 0.45
  - id: repeat_rate_base
    kind: value
    description: planted repeat_rate_base = 0.2
  - id: excluded_products
    kind: value
    description: planted excluded_products = 2
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which products do new customers come back for?
- What share of first-time buyers of each item reorder within two months?
- Which product lines have the weakest repeat rate?
references:
- repeat purchase
- survival of first buyers
- Wilson interval
---
## Use when

The question is which products bring a first-time buyer back: "Which products'
first-time buyers return within 60 days?", "Did the March price change reduce
repeat orders?" (as the descriptive half; the causal half is
`difference_in_differences`). Not customer churn (the `churn` deep skill).

## Clarify first

- The window (60 days by default) and whether a repeat must be the same product.
- Which column identifies the product at the right level (SKU vs product line).
- Whether returns should cancel a purchase.

## Method

1. First purchase per (customer, product); drop those inside the last window of
   the data (they are right-censored).
2. Repeat flag: a later purchase of the same product within the window.
3. Per product: eligible first buyers, repeaters, rate, Wilson interval.
4. Rank by the lower bound among products with at least 50 eligible first buyers.

## Statistical guards

See `checks`: right-censoring handled; Wilson intervals; a first-buyer floor;
ranking by lower bound; same-product definition; window and end date stated.

## Report

Headline: "Of products with 50+ first buyers before <date>, <P> has the highest
60-day repeat rate: <rate> (<interval>), against a typical <median>." The
ranking table, horizontal bars with intervals, caveats (excluded recent buyers,
unranked products).
