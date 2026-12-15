---
name: adtech-supply-demand
version: "1.0"
status: planned
description: Supply and demand for ad impressions by placement, with fill rate, bid density, floor-price effects and budget pacing
domain: adtech
level: statistics
editions: [oss, free, professional, enterprise]
sources: {min: 1, max: 2}
roles:
  required:
    - {role: timestamp, hints: [auction_time, hour]}
    - {role: impression, hints: [ad_requests, auctions, inventory]}
  optional:
    - {role: win, hints: [filled_impressions, wins]}
    - {role: bid, hints: [bids, bid_count, avg_bid]}
    - {role: floor_price}
    - {role: spend}
    - {role: budget}
    - {role: channel, hints: [placement, ad_unit, site, app]}
    - {role: location, hints: [geo, country]}
    - {role: click}
steps:
  - {id: s1, uses: recipe:profile, lane: supply}
  - {id: s2, uses: recipe:trend, params: {measure: $impression, time: $timestamp, dimension: $channel}, lane: supply, after: [s1]}
  - {id: s3, uses: primitive:fill_rate, params: {requests: $impression, filled: $win, by: [$channel, $location], time: $timestamp}, lane: supply, after: [s1]}
  - {id: s4, uses: primitive:bid_density, params: {bids: $bid, auctions: $impression, by: $channel}, lane: demand, after: [s1]}
  - {id: s5, uses: primitive:floor_price_effect, params: {floor: $floor_price, filled: $win, revenue: $spend, bands: 8}, lane: floor, after: [s3]}
  - {id: s6, uses: primitive:pacing, params: {spend: $spend, budget: $budget, time: $timestamp}, lane: pacing, after: [s1]}
checks: [period_completeness, min_rows, duplicates, unit_consistency, multiple_testing_control, causal_wording]
outputs: [table, chart, metric, report_section, notebook]
swarm:
  lanes: [supply, demand, floor, pacing]
  min_lanes: 2
  essential: [supply, demand]
  merge: worst_verdict
dataset:
  generator: avaloka.skills.datasets.adtech:generate
  seed: 7
  planted_truth:
    - {id: fill_rate_by_placement, kind: value, description: "the planted fill rates: 0.92 web, 0.61 app, 0.35 video"}
    - {id: floor_cliff, kind: value, description: "the floor-price band above which fill drops by half, 2.50 CPM"}
    - {id: underpaced_campaigns, kind: set, description: "the 3 campaigns spending under 60 percent of budget curve by day 20"}
    - {id: bid_density_low_hours, kind: set, description: "the 4 hours of day with fewer than 1.2 bids per auction"}
questions:
  - "What is our fill rate by placement and where is unsold inventory?"
  - "How does the floor price affect fill and revenue?"
  - "Which campaigns are underpacing against budget?"
  - "Is bid density falling on mobile app inventory?"
  - "Analyse impression supply and demand for the last month"
references: [Auction theory basics, Fill rate and yield management, Reserve prices, Budget pacing, Time-of-day effects]
---
## Use when
The data is auction, impression or ad-delivery logs (requests, fills, bids, floors, spend) and the question is about inventory supply, advertiser demand, yield, floors or pacing.

## Clarify first
Ask which column counts requested impressions when both requests and filled impressions exist and the names do not settle it. Ask the budget period (daily vs flight) only when a budget column exists without a period.

## Method
Supply lane: impression trend by placement and fill rate by placement, geography and hour. Demand lane: bids per auction and win share by price band. Floor lane: fill and revenue by floor-price band with a monotonicity check (fill should fall as the floor rises; a non-monotone band is reported). Pacing lane: cumulative spend against the linear budget curve by day with the under- and over-pacing campaigns listed.

## Statistical guards
Rates are computed from counts, never averaged from rates. Hours or days missing from the log are shown as gaps, not zeros. Floor-band effects are described as association; an uplift claim needs the ab_test recipe on a floor experiment. Comparisons across many placements use an adjusted level. Currency and CPM units must be consistent or the run is qualified with unit_consistency.

## Report
Headline: overall fill rate, the placement with most unsold inventory, and the floor band where fill falls. Charts: fill by placement over time, fill and revenue by floor band, pacing curves. Tables: placement supply table, floor table, campaign pacing table. Evidence: counts behind every rate, gap periods, unit check.
