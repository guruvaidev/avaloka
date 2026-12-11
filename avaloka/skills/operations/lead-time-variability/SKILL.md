---
name: lead-time-variability
version: '1.0'
status: ready
description: Compare supplier or route lead times by their distribution, not their mean, and name the one whose
  tail makes planning hardest.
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
  - role: measure
    hints:
    - lead_time_days
    - lead_time
    - days_to_deliver
    - cycle_days
  - role: dimension
    hints:
    - supplier
    - vendor
    - carrier
    - route
    - origin
  optional:
  - role: timestamp
    hints:
    - order_date
    - received_date
    - ship_date
  - role: unit_id
    hints:
    - po_number
    - order_id
  - role: stage
    hints:
    - status
    - state
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: closed_orders
  uses: sql:closed_orders
  params:
    exclude: open_orders
  lane: online
  query: |
    -- order_date and received_date are the columns bound to {timestamp} (many)
    SELECT {unit_id} AS po_number, {dimension} AS supplier,
           date_diff('day', order_date, received_date) AS lead_time_days
    FROM t
    WHERE received_date IS NOT NULL AND {stage} <> 'open'
  after:
  - profile
- id: quantiles
  uses: primitive:numpy.percentile
  params:
    q:
    - 50
    - 90
    - 95
    by: dimension
    plus:
    - cv
    - count
  lane: online
  after:
  - closed_orders
- id: location
  uses: primitive:scipy.stats.kruskal
  lane: online
  after:
  - quantiles
- id: dispersion
  uses: primitive:scipy.stats.levene
  params:
    center: median
    true: log_lead_time
  lane: online
  after:
  - location
- id: pairwise_tail
  uses: primitive:scipy.stats.levene
  params:
    against: median_p90_supplier
    correction: holm
  lane: online
  after:
  - dispersion
- id: pairwise_location
  uses: primitive:scipy.stats.mannwhitneyu
  params:
    only_if: location_rejects
    correction: holm
  lane: online
  after:
  - pairwise_tail
checks:
- id: rank_test_when_skewed
  guard: Lead times are right-skewed, so the median and p90 are the figures; a mean is shown only beside them and
    never as the headline. A supplier can match the others on median and still be the problem; the report ranks
    by p90 and by p90/median, not by median alone. A wider tail with the same median is a dispersion difference,
    so the omnibus test is Brown-Forsythe (Levene about the median) on log lead times; Kruskal-Wallis is reported
    as the location test and a non-rejection there is not read as "no difference".
- id: min_group_n
  guard: A supplier with fewer than 30 closed orders is listed with its figures but excluded from the tests and
    from the "widest tail" ranking.
- id: right_censoring
  guard: Orders not yet received are excluded (right-censored) and their count is reported; including them as of
    today would understate every lead time.
- id: unit_consistency
  guard: Whether lead time is in calendar or business days is stated; mixed sources are converted before comparison.
- id: multiple_testing_control
  guard: Pairwise tests (Levene for spread, Mann-Whitney for location) run only when the matching omnibus test rejects,
    Holm-adjusted.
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
  generator: avaloka.skills.datasets.lead_time_variability:dataset
  seed: 20261129
  planted_truth:
  - id: widest_tail_supplier
    kind: label
    description: planted widest_tail_supplier = "S4"
  - id: p90_ratio_min
    kind: value
    description: planted p90_ratio_min = 1.8
  - id: dispersion_p_max
    kind: value
    description: planted dispersion_p_max = 0.01
  - id: same_median
    kind: label
    description: planted same_median = true
  - id: location_differs
    kind: label
    description: planted location_differs = false
questions:
- Which supplier's lead time is the most variable?
- Do our three carriers differ in delivery time, beyond the average?
- Which route has the worst 90th-percentile transit time?
references:
- lead time
- variability
- Kruskal-Wallis
- Mann-Whitney
- robust statistics
---
## Use when

Several suppliers, carriers or routes and the question is which one is hard to plan
around: "Which supplier is least reliable?", "Whose lead times have the longest tail?".
Not for the buffer that follows from it (`safety_stock`), not for a late/on-time rate
(`defect_rate_comparison`), not for one supplier over time (`trend_decomposition`).

## Clarify first

- Order and receipt columns if lead time is not already a column, and the day basis.
- Whether partial receipts count at first or last delivery.
- Which suppliers are in scope; small ones are shown but not tested.

## Method

1. `recipe:profile`; closed orders only (a received date exists).
2. Per supplier: count, median, p90, p95, CV, mean, in SQL / numpy.
3. Two omnibus tests across suppliers with ≥ 30 orders: Kruskal-Wallis for location
   and Brown-Forsythe on log lead times for dispersion.
4. If dispersion rejects: Levene of each supplier against the supplier with the median
   p90, Holm-adjusted; if location rejects, Mann-Whitney likewise.
5. Rank by p90 and by p90/median; the headline is the supplier with the widest tail.

## Statistical guards

See `checks`: quantiles not means; minimum orders; open orders excluded; day basis
declared; omnibus before pairwise; tail ranked separately from median.

## Report

Headline: "<supplier> has the same median lead time (<m> days) as the others but a p90
of <p90>, <ratio>× the rest; spreads differ (Brown-Forsythe p = <p>) while medians do not
(Kruskal-Wallis p = <p2>)." Then the
quantile table, boxplots, the pairwise table and caveats (open orders excluded, basis).
