---
name: bid-landscape-floor
version: '1.0'
status: planned
description: Estimate, per placement, how win rate rises with bid price and where the floor sits, so a bidder knows
  the price below which it never wins; the full supply-demand pipeline is the deep adtech_supply_demand skill.
domain: adtech
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 16
roles:
  required:
  - role: measure
    hints:
    - bid
    - bid_price
    - bid_cpm
  - role: outcome
    hints:
    - won
    - win
    - is_win
  - role: dimension
    hints:
    - placement
    - placement_id
    - ad_unit
    - deal_id
  optional:
  - role: timestamp
    hints:
    - timestamp
    - auction_time
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: bins
  uses: primitive:pandas.qcut
  params:
    q: 20
    by: dimension
  lane: sampled_online
  after:
  - profile
- id: win_curve
  uses: sql:win_curve
  params:
    rate: won
    by:
    - dimension
    - bid_bin
  lane: online
  query: "-- bid_bin: ten equal-count bid bands per placement (the preceding qcut step, done in SQL)\nWITH b AS\
    \ (\n  SELECT {dimension} AS placement, {measure} AS bid, {outcome} AS won,\n         ntile(10) OVER (PARTITION\
    \ BY {dimension} ORDER BY {measure}) AS bid_bin\n  FROM t)\nSELECT placement, bid_bin, count(*) AS bids, avg(won)\
    \ AS win_rate,\n       min(bid) AS bin_low, max(bid) AS bin_high\nFROM b GROUP BY 1, 2 HAVING count(*) >= 50\
    \ ORDER BY 1, bin_low\n"
  after:
  - bins
- id: floor
  uses: primitive:floor_price_effect
  params:
    method: step_detect
    min_bids_per_bin: 50
  lane: online
  after:
  - win_curve
checks:
- id: min_group_n
  guard: A bid bin with fewer than fifty bids is merged with its neighbour before the win curve is read; the floor
    is never placed inside a sparse bin. The floor is estimated per placement (or deal); a pooled floor across placements
    is refused because floors differ by inventory.
- id: monotone_bins
  guard: Win rate must be non-decreasing in bid after binning; a decreasing stretch is reported as a data problem
    (mixed auction types or currencies), not smoothed over.
- id: contamination_bound
  guard: A floor is claimed only when the win rate steps from near zero to a materially higher level within one
    bin width; a gradual slope is reported as no detectable floor.
- id: scope_limit_stated
  guard: Supply-demand matching, pacing against fill and the economics of raising bids are routed to adtech_supply_demand,
    which owns the floor-price step; this skill reports the landscape only.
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
  generator: avaloka.skills.datasets.bid_landscape_floor:dataset
  seed: 20261129
  planted_truth:
  - id: floor_price
    kind: value
    description: planted floor_price = 1.2
  - id: placements
    kind: value
    description: planted placements = 3
questions:
- What is the floor price on the homepage video unit?
- How does our win rate change as we raise the bid on deal D-14?
- Below which CPM are we wasting bids on the native placement?
references:
- demand estimation
- elasticity
---
## Use when

A bidder wants to see how its win rate changes with price on a placement, and where the
floor is: "Below what CPM do we never win on placement P?", "How steep is the win
curve on the homepage unit?". The input is bid-level logs with a win flag. For
matching supply to demand, fill-rate economics and the floor estimate feeding a pricing
decision, use the deep skill `adtech_supply_demand`; this skill is the descriptive
landscape it builds on, kept separate so the planner can answer the smaller question
without running the pipeline.

## Clarify first

- Which column is the bid, in which currency and unit (CPM vs per impression).
- The placement or deal column, and whether first- and second-price auctions are mixed.
- The time window: floors move, so the landscape is per period.

## Method

1. `recipe:profile`; currency and auction type checked for consistency.
2. Twenty quantile bins of bid per placement, merged below fifty bids.
3. Win rate per bin with a Wilson interval (the win curve).
4. Floor detection (`adtech.bid_landscape`, planned): the bin where the win rate steps
   from under 5% to a materially higher plateau; its lower edge is the floor estimate
   with the bin width as its uncertainty.

## Statistical guards

The `checks` list is the contract: sparse bins merged; per placement; monotonicity
checked not assumed; a floor is a step not a slope; the economics go to the deep skill.

## Report

Headline: "On <placement>, win rate rises from <a>% below <floor> to <b>% above it; no
wins observed under <floor>." Then the bin table, the win-curve chart per placement, and
caveats (bins merged, mixed auction types, the period).
