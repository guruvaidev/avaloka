---
name: supplier-risk-scoring
version: '1.0'
status: ready
description: Rank suppliers by a transparent weighted risk score built from on-time delivery, lead-time spread,
  defect rate and spend concentration, each scaled and weighted in the open, as a ranking aid rather than a decision.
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
  - role: dimension
    hints:
    - supplier
    - supplier_id
    - vendor
  - role: timestamp
    hints:
    - order_date
    - promised_date
    - delivered_date
  - role: measure
    hints:
    - lead_time_days
    - spend
    - amount
    - defects
    - qty_rejected
  optional:
  - role: unit_id
    hints:
    - po_number
    - order_id
  - role: outcome
    hints:
    - on_time
    - late
    - delivered_on_time
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: per_supplier
  uses: sql:per_supplier
  params:
    aggregates:
    - count
    - on_time_rate
    - spend_share
    - defect_rate
    exclude: open_orders
  lane: online
  query: |
    -- order_date, promised_date and delivered_date are the columns bound to {timestamp} (many);
    -- spend binds {measure}; qty and qty_rejected give the defect rate; {outcome} is the on-time flag
    SELECT {dimension} AS supplier,
           count(*) AS deliveries,
           sum(CAST({outcome} AS INTEGER)) AS on_time,
           quantile_cont(date_diff('day', order_date, delivered_date), 0.5) AS lead_time_median,
           quantile_cont(date_diff('day', order_date, delivered_date), 0.9) AS lead_time_p90,
           sum(qty_rejected) * 1.0 / NULLIF(sum(qty), 0) AS defect_rate,
           sum({measure}) / sum(sum({measure})) OVER () AS spend_share,
           count(DISTINCT category) AS categories
    FROM t
    WHERE delivered_date IS NOT NULL   -- open orders excluded
    GROUP BY 1
    HAVING count(*) >= 20
  after:
  - profile
- id: on_time_lower_bound
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
    alpha: 0.05
  lane: online
  after:
  - per_supplier
- id: lead_time_spread
  uses: primitive:numpy.percentile
  params:
    percentiles:
    - 50
    - 90
  lane: online
  after:
  - on_time_lower_bound
- id: score
  uses: sql:score
  params:
    weights:
      on_time: 0.35
      lead_time_spread: 0.25
      defects: 0.25
      concentration: 0.15
    scale: min_max
  lane: online
  query: |
    WITH comp AS (
      SELECT supplier, deliveries,
             1 - ((on_time + 1.92) / (deliveries + 3.84)
                  - 1.96 * sqrt((on_time * (deliveries - on_time) * 1.0 / deliveries + 0.96) / deliveries) / (1 + 3.84 / deliveries)) AS late_component,   -- 1 - Wilson lower bound
             lead_time_p90 / NULLIF(lead_time_median, 0) AS spread_component,
             defect_rate AS defect_component,
             spend_share AS concentration_component
      FROM per_supplier
    ),
    scaled AS (
      SELECT supplier, deliveries,
             (late_component - min(late_component) OVER ()) / NULLIF(max(late_component) OVER () - min(late_component) OVER (), 0) AS late_s,
             (spread_component - min(spread_component) OVER ()) / NULLIF(max(spread_component) OVER () - min(spread_component) OVER (), 0) AS spread_s,
             (defect_component - min(defect_component) OVER ()) / NULLIF(max(defect_component) OVER () - min(defect_component) OVER (), 0) AS defect_s,
             (concentration_component - min(concentration_component) OVER ()) / NULLIF(max(concentration_component) OVER () - min(concentration_component) OVER (), 0) AS conc_s
      FROM comp
    )
    SELECT supplier, deliveries,
           0.35 * late_s + 0.25 * spread_s + 0.25 * defect_s + 0.15 * conc_s AS risk_score
    FROM scaled
    ORDER BY risk_score DESC
  after:
  - lead_time_spread
checks:
- id: min_group_n
  guard: A supplier with fewer than twenty closed deliveries is reported as insufficient history and is not scored.
- id: wilson_not_wald
  guard: On-time performance enters the score as the Wilson 95% lower bound of the on-time rate, so a supplier with
    few deliveries is not rewarded for a lucky streak.
- id: declared_before_running
  guard: The four weights are stated before scoring and sum to one; a change of weights is a new run, not a tweak
    of the ranking.
- id: right_censoring
  guard: Orders without a delivery date are excluded from on-time and lead-time figures (they are right-censored),
    and their count is shown per supplier.
- id: scope_limit_stated
  guard: The score ranks suppliers for review; the report never calls a supplier "bad" or recommends termination,
    and shows each component beside the score.
- id: rows_listed_not_deleted
  guard: A supplier that is the only source of a category (concentration 1.0) is flagged whatever its score, since
    single sourcing is a risk the score cannot weigh.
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
  generator: avaloka.skills.datasets.supplier_risk_scoring:dataset
  seed: 20261129
  planted_truth:
  - id: high_risk
    kind: set
    description: planted high_risk = ["S07", "S14", "S22"]
  - id: single_source
    kind: label
    description: planted single_source = "S19"
questions:
- Which three suppliers carry the most delivery risk this year?
- Rank our packaging suppliers by on-time performance and lead-time variability.
- Do we have any single-source suppliers with a poor on-time record?
references:
- lead time
- variability
---
## Use when

Procurement wants a ranked view of supplier risk from delivery history: "Which suppliers
should we review this quarter?", "Who is our riskiest single source?". Delivery-level
data with promised and actual dates, spend and rejects. Not for one supplier's lead-time
distribution alone (use `lead_time_variability`) or for stock levels (use `safety_stock`).

## Clarify first

- The weights, if the asker has a policy; otherwise the defaults are shown and used.
- Whether on-time means by the promised date or within a tolerance window.
- The category column for concentration, when spend is split by category.

## Method

1. `recipe:profile`; open orders (no delivery date) excluded and counted.
2. Per supplier: closed deliveries, on-time rate, lead-time median and p90, defect rate,
   share of spend overall and within category.
3. Components scaled 0–1 across scored suppliers: 1 − Wilson lower bound of on-time;
   p90/median lead-time ratio; defect rate; spend concentration.
4. Score = Σ weight × component with declared weights (0.35, 0.25, 0.25, 0.15).
5. Single-source suppliers flagged regardless of score.

## Statistical guards

The `checks` list is the contract: twenty deliveries minimum; Wilson lower bound; weights
declared and summing to one; open orders censored; a ranking aid with components shown;
single sourcing flagged.

## Report

Headline: "<k> suppliers scored; highest risk <S1>, <S2>, <S3>; <S> is a single source
for <category>." Then the scorecard (components and score), a bar chart, and caveats
(unscored suppliers, open orders, the weights).
