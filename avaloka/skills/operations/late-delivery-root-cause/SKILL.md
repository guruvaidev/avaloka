---
name: late-delivery-root-cause
version: '1.0'
status: ready
description: Find which carrier, lane and weekday combination carries a late-delivery problem, with the cell's excess
  over expectation and its share of all late deliveries, one factor at a time and then the interaction.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 43
roles:
  required:
  - role: outcome
    hints:
    - late
    - is_late
    - delayed
    - on_time
    - sla_missed
  - role: dimension
    hints:
    - carrier
    - lane
    - route
    - weekday
    - warehouse
    - dock
  optional:
  - role: timestamp
    hints:
    - ship_date
    - promised_date
    - delivered_at
  - role: unit_id
    hints:
    - shipment_id
    - order_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: one_factor
  uses: recipe:segment
  params:
    measure: late
    by: each_dimension
  lane: online
  after:
  - profile
- id: cells
  uses: sql:cells
  params:
    aggregates:
    - count
    - sum_late
    by:
    - carrier
    - lane
    - weekday
  lane: online
  query: |
    -- carrier, lane and weekday are the columns bound to {dimension} (many)
    SELECT carrier, lane, weekday,
           count(*) AS shipments, sum(CAST({outcome} AS INTEGER)) AS late,
           sum(CAST({outcome} AS INTEGER)) * 1.0 / count(*) AS late_rate
    FROM t
    GROUP BY 1, 2, 3
    HAVING count(*) >= 30
    ORDER BY late DESC
  after:
  - one_factor
- id: independence
  uses: primitive:scipy.stats.chi2_contingency
  params:
    min_expected: 5
  lane: online
  after:
  - cells
- id: residuals
  uses: sql:residuals
  params:
    statistic: standardised_residual
    rank: desc
  lane: online
  query: |
    WITH totals AS (
      SELECT sum(shipments) AS n, sum(late) AS late_total FROM cells
    )
    SELECT c.carrier, c.lane, c.weekday, c.shipments, c.late, c.late_rate,
           c.shipments * t.late_total / t.n AS expected_late,
           (c.late - c.shipments * t.late_total / t.n)
             / sqrt(c.shipments * t.late_total / t.n * (1 - t.late_total / t.n)) AS standardised_residual,
           c.late * 1.0 / t.late_total AS share_of_late,
           c.late_rate / NULLIF((t.late_total - c.late) * 1.0 / (t.n - c.shipments), 0) AS rate_ratio
    FROM cells c, totals t
    ORDER BY standardised_residual DESC
  after:
  - independence
checks:
- id: expected_count_min5
  guard: A carrier × lane × weekday cell with fewer than 30 shipments is merged into "other" before ranking, and
    the number merged is reported. Chi-square is reported only when every expected count is at least 5; otherwise
    the ranking by residual stands without a p-value.
- id: robustness_cross_check
  guard: Late rate by each factor alone is shown before the interaction so a carrier that is late everywhere is
    not read as a lane problem.
- id: effect_size_reported
  guard: The headline cell carries both its share of all late deliveries and its rate ratio against the rest; a
    high share from a high-volume cell at the base rate is not a finding.
- id: causal_wording
  guard: Carriers and lanes were not assigned at random, so the report says "accounts for" and "is associated with",
    never "caused".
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
  generator: avaloka.skills.datasets.late_delivery_root_cause:dataset
  seed: 20261129
  planted_truth:
  - id: carrier
    kind: label
    description: planted carrier = "B"
  - id: lane
    kind: label
    description: planted lane = "cross_dock"
  - id: weekday
    kind: label
    description: planted weekday = "Tue"
  - id: share_of_late
    kind: value
    description: planted share_of_late = 0.33
  - id: rate_ratio_min
    kind: value
    description: planted rate_ratio_min = 2.5
questions:
- Which carrier and lane combination is behind our late deliveries?
- Is Tuesday's cross-dock the reason for the SLA misses?
- Where do most of the damaged parcels come from, by hub and carrier?
references:
- root cause
- segment × factor
- contingency tables
- chi-square
---
## Use when

A rate of bad outcomes (late, damaged, returned, missed SLA) has to be traced to a
combination of operational factors: "What is behind the late shipments this
quarter?", "Which lane and carrier are the problem?". Not for a single factor
(use `defect_rate_comparison`), not for a trend over time (use `trend_decomposition`),
not for model-based scoring of individual shipments (`anomaly_iforest` is the deep skill).

## Clarify first

- What "late" means: against the promised date, a fixed SLA, or the carrier's own estimate.
- Which factors are in scope (carrier, lane, weekday, warehouse); three is the practical limit.
- Whether shipments still in transit are in the file; they are not late yet and are excluded.

## Method

1. `recipe:profile` for the binary target and the factor cardinalities.
2. `recipe:segment` on the target by each factor alone: the one-factor late rates.
3. Cell counts and late counts by carrier × lane × weekday in SQL; small cells merged.
4. Chi-square of independence on the carrier × lane table (expected counts checked),
   and the standardised residual of every cell; cells ranked by residual.
5. For the top cell: its late count over all late deliveries (share) and its late
   rate over the late rate of every other shipment (rate ratio).

## Statistical guards

See `checks`: small cells merged; expected counts for the test; one factor before the
interaction; share and rate ratio reported together; associational wording.

## Report

Headline: "<carrier> on the <lane> lane on <weekday> accounts for <share> of late
deliveries at <ratio>× the late rate of everything else." Then the one-factor table,
the top-cell table with residuals, a heatmap of late rate by carrier × lane, and caveats.
