---
name: stress-scenario-grid
version: '1.0'
status: ready
description: Revalue a positions table under a declared grid of rate and spread shocks with a duration-convexity
  approximation, run the grid as parallel lanes and merge, and prove the merged grid equals a single pass.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 90
- 17
roles:
  required:
  - role: unit_id
    hints:
    - position_id
    - instrument_id
    - isin
  - role: measure
    hints:
    - notional
    - market_value
    - exposure
    - duration
    - modified_duration
    - dv01
    - convexity
    - spread_duration
    - credit_duration
    many: true
  optional:
  - role: dimension
    hints:
    - book
    - desk
    - portfolio
    - currency
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: declare_grid
  uses: sql:declare_grid
  params:
    rate_bp:
    - -100
    - 0
    - 100
    - 200
    - 300
    spread_bp:
    - 0
    - 50
    - 100
    - 200
  lane: online
  query: |
    SELECT rate_bp, spread_bp
    FROM (SELECT unnest([-100, 0, 100, 200, 300]) AS rate_bp)
    CROSS JOIN (SELECT unnest([0, 50, 100, 200]) AS spread_bp)
    ORDER BY 1, 2
  after:
  - profile
- id: shard
  uses: primitive:avaloka.swarm_sizing.size_fleet
  params:
    by: position_id
  lane: online
  after:
  - declare_grid
- id: revalue
  uses: sql:revalue
  params:
    formula: -N*(D*dy - 0.5*C*dy^2) - N*SD*ds
    per: lane
  lane: batch
  query: |
    -- notional, duration, convexity and spread_duration are the columns bound to {measure} (many);
    -- positions are sharded into $lanes lanes by {unit_id}; each lane revalues its shard, merge sums the lanes
    SELECT hash(p.{unit_id}) % $lanes AS lane, g.rate_bp, g.spread_bp, p.{dimension} AS book,
           sum(-p.notional * (p.duration * g.rate_bp / 10000.0 - 0.5 * p.convexity * power(g.rate_bp / 10000.0, 2))
               - p.notional * p.spread_duration * g.spread_bp / 10000.0) AS pnl
    FROM t p CROSS JOIN declare_grid g
    GROUP BY 1, 2, 3, 4
  after:
  - shard
- id: merge
  uses: sql:merge
  params:
    aggregate: sum
    by:
    - rate_bp
    - spread_bp
  lane: online
  query: |
    SELECT rate_bp, spread_bp, sum(pnl) AS pnl
    FROM revalue
    GROUP BY 1, 2
    ORDER BY pnl ASC
  after:
  - revalue
- id: parity
  uses: sql:parity
  params:
    rule: merged grid equals single-pass grid within 1e-6 of notional
  lane: online
  query: |
    WITH single_pass AS (
      SELECT g.rate_bp, g.spread_bp,
             sum(-p.notional * (p.duration * g.rate_bp / 10000.0 - 0.5 * p.convexity * power(g.rate_bp / 10000.0, 2))
                 - p.notional * p.spread_duration * g.spread_bp / 10000.0) AS pnl
      FROM t p CROSS JOIN declare_grid g GROUP BY 1, 2
    )
    SELECT max(abs(m.pnl - s.pnl)) <= 1e-6 * (SELECT sum(abs(notional)) FROM t) AS parity
    FROM merge m JOIN single_pass s USING (rate_bp, spread_bp)
  after:
  - merge
checks:
- id: declared_before_running
  guard: The shock grid is written into the report before any revaluation; cells are never added after seeing results.
- id: control_total_tie_out
  guard: The merged grid from parallel lanes must equal the single-pass grid cell by cell within rounding; a mismatch
    is a refusal, never averaged away.
- id: scope_limit_stated
  guard: The report says the loss is a duration-convexity (and spread-duration) approximation, first and second
    order only, and names the positions without a duration that were excluded. A scenario is a conditional revaluation;
    the report never attaches a probability or a VaR-style confidence to a cell.
- id: unit_consistency
  guard: Losses are negative and gains positive in every cell; the convention is stated once above the grid. Positions
    in more than one currency are converted at stated rates before summing; unconverted mixed currencies are a refusal.
outputs:
- metric
- chart
- table
- report_section
swarm:
  lanes:
  - online
  - batch
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.stress_scenario_grid:dataset
  seed: 20261129
  planted_truth:
  - id: worst_rate_bp
    kind: value
    description: planted worst_rate_bp = 300
  - id: worst_spread_bp
    kind: value
    description: planted worst_spread_bp = 200
  - id: lanes
    kind: value
    description: planted lanes = 3
  - id: merge_parity
    kind: label
    description: planted merge_parity = true
questions:
- Run a rate-shock grid on the positions file and show the worst case.
- Which book loses most if spreads widen 100 bp while rates rise 200 bp?
- Do the parallel runs match a single pass over the whole book?
references:
- scenario analysis
- sensitivity
---
## Use when

A risk team wants a portfolio revalued under a grid of shocks, at scale and with the
arithmetic provable: "What does a 300 bp rate rise with a 200 bp spread widening do
to the book?", "Which desk loses most in the corner scenarios?". Not for probabilistic
risk measures, not for historical simulation; this skill is a deterministic grid.

## Clarify first

- The grid (rate and spread shocks in basis points), if not stated.
- Whether convexity and spread duration columns exist; without them the approximation is first-order.
- The currency and conversion rates for a multi-currency book.

## Method

1. `recipe:profile`; declare the grid.
2. Size the fleet from the row count and shard positions by id across lanes.
3. In each lane, for each cell: loss = −N(D·Δy − ½·C·Δy²) − N·SD·Δs, summed by book.
4. Merge lanes by summing per cell; compare with a single pass over all rows.
5. Report the grid, the worst cell, and the worst cells by book.

## Statistical guards

There is no sampling and no inference: the guards fix the order of operations (grid
first), the parity proof (merged equals single pass), the named approximation, the
sign convention, and the absence of probability language.

## Report

Headline: "Under the <rate> bp / <spread> bp scenario the portfolio loses <amount>
(<pct> of market value); <book> contributes <share>." The heatmap, the grid table,
worst cells by book, excluded positions, and caveats.
