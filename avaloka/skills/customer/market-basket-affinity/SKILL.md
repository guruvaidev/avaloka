---
name: market-basket-affinity
version: '1.0'
status: ready
description: Find item pairs bought together more often than their popularity predicts, ranked by lift with support
  and both-way confidence, so popular items do not crowd the list.
domain: customer
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 58
- 59
roles:
  required:
  - role: key
    hints:
    - basket_id
    - order_id
    - transaction_id
    - receipt_id
  - role: dimension
    hints:
    - item
    - product
    - sku
    - product_name
  optional:
  - role: timestamp
    hints:
    - order_date
  - role: measure
    hints:
    - quantity
    - amount
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: item_support
  uses: sql:item_support
  params:
    distinct:
    - basket
    - item
  lane: online
  query: |
    WITH lines AS (SELECT DISTINCT {key} AS basket, {dimension} AS item FROM t),
    baskets AS (SELECT count(DISTINCT basket) AS n FROM lines)
    SELECT item, count(*) AS baskets_with_item, count(*) * 1.0 / (SELECT n FROM baskets) AS support
    FROM lines GROUP BY 1 ORDER BY support DESC
  after:
  - profile
- id: pair_support
  uses: sql:pair_support
  params:
    self_join_on: basket
    order: item_a_lt_item_b
    min_support_baskets: 0.01
  lane: sampled_online
  query: |
    WITH lines AS (SELECT DISTINCT {key} AS basket, {dimension} AS item FROM t),
    n AS (SELECT count(DISTINCT basket) AS baskets FROM lines),
    item AS (SELECT item, count(*) * 1.0 / (SELECT baskets FROM n) AS support FROM lines GROUP BY 1),
    pair AS (
      SELECT a.item AS item_a, b.item AS item_b, count(*) * 1.0 / (SELECT baskets FROM n) AS support_ab
      FROM lines a JOIN lines b ON a.basket = b.basket AND a.item < b.item
      GROUP BY 1, 2)
    SELECT p.item_a, p.item_b, p.support_ab,
           p.support_ab / ia.support AS confidence_a_to_b,
           p.support_ab / ib.support AS confidence_b_to_a,
           p.support_ab / (ia.support * ib.support) AS lift
    FROM pair p JOIN item ia ON ia.item = p.item_a JOIN item ib ON ib.item = p.item_b
    WHERE p.support_ab >= 0.01 AND p.support_ab / (ia.support * ib.support) > 1.2
    ORDER BY lift DESC
  after:
  - item_support
checks:
- id: exposure_offset
  guard: Support is the share of distinct baskets containing the pair, after de-duplicating item lines within a
    basket; rows are never the denominator.
- id: min_group_n
  guard: Pairs under 1 % of baskets (and under 20 baskets in absolute terms) are not reported however high their
    lift.
- id: effect_size_reported
  guard: Rules are ranked by lift, with confidence shown both ways; a popular item's high confidence is not a rule
    unless its lift exceeds 1.2.
- id: scope_limit_stated
  guard: Only item pairs are mined; triples are out of scope and the report says so.
- id: lane_by_volume
  guard: More than 2,000 distinct items sends the pair join to the sampled lane and the report names the sample.
- id: causal_wording
  guard: Items are "bought together", never "drive" or "cause" each other's purchase.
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
  generator: avaloka.skills.datasets.market_basket_affinity:dataset
  seed: 20261129
  planted_truth:
  - id: planted_pairs
    kind: set
    description: planted planted_pairs = [["pasta", "pasta_sauce"], ["chips", "salsa"], ["razor", "shaving_foam"]]
  - id: decoy_item
    kind: label
    description: planted decoy_item = "bananas"
  - id: min_lift
    kind: value
    description: planted min_lift = 3.0
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which products are most often bought together?
- What goes into the basket with the pasta sauce?
- Are there pairs worth bundling at lunch on Tuesdays?
references:
- association rules
- lift
---
## Use when

The question is which products go together in a basket: "What is bought with
X?", "Which pairs should sit next to each other?", "What should we bundle?".
Not for which products bring customers back (`repeat_purchase`) and not for
customer segments (`rfm_segmentation`).

## Clarify first

- What a basket is (an order, a receipt, a session) if several keys exist.
- Whether returns or zero-quantity lines should be dropped.
- The minimum support if the catalogue is long-tailed.

## Method

1. Distinct (basket, item) lines; item support = baskets with the item / baskets.
2. Pair support from a self-join on basket with item_a < item_b, keeping pairs at or
   above the support floor.
3. Lift = support(a,b) / (support(a) × support(b)); confidence a→b and b→a.
4. Rules with lift above 1.2, ranked by lift.

## Statistical guards

See `checks`: baskets not rows; a support floor in share and count; lift ranks,
confidence informs; pairs only; the sampled lane for long catalogues; no causal
wording.

## Report

Headline: "<a> and <b> appear together in <support>% of baskets, <lift>× more
than chance (confidence <a→b>, <b→a>)." The rules table, a lift heatmap of the
top items, caveats (support floor, items dropped, sample used).
