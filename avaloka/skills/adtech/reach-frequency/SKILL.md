---
name: reach-frequency
version: '1.0'
status: ready
description: Measure how many distinct users a campaign reached, how often, how much delivery went past the frequency
  cap, and the effective reach at three or more exposures.
domain: adtech
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 16
- 19
roles:
  required:
  - role: unit_id
    hints:
    - user_id
    - device_id
    - cookie_id
    - household_id
  - role: timestamp
    hints:
    - timestamp
    - event_time
    - impression_time
  optional:
  - role: dimension
    hints:
    - campaign_id
    - placement
    - creative
  - role: measure
    hints:
    - impressions
    - exposures
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: frequency
  uses: sql:frequency
  params:
    count: impressions
    by:
    - id
    window: campaign
  lane: sampled_online
  query: |
    WITH dedup AS (SELECT DISTINCT * FROM t)
    SELECT {unit_id}, count(*) AS impressions FROM dedup GROUP BY 1
  after:
  - profile
- id: distribution
  uses: primitive:numpy.percentile
  params:
    percentiles:
    - 50
    - 90
    - 99
  lane: online
  after:
  - frequency
- id: beyond_cap
  uses: sql:beyond_cap
  params:
    cap: 10
  lane: online
  query: |
    WITH dedup AS (SELECT DISTINCT * FROM t),
    freq AS (SELECT {unit_id}, count(*) AS impressions FROM dedup GROUP BY 1)
    SELECT count(*) AS reach,
           sum(impressions) AS impressions,
           sum(greatest(impressions - $cap, 0)) * 1.0 / sum(impressions) AS beyond_cap_share,
           count(*) FILTER (WHERE impressions >= 3) * 1.0 / count(*) AS reach_3plus_share
    FROM freq
  after:
  - distribution
- id: interval
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
  lane: online
  after:
  - beyond_cap
checks:
- id: duplicates
  guard: Reach counts distinct values of one declared identifier; the report says whether that identifier is a person,
    a household, a device or a cookie, and never calls devices or cookies people. Exact duplicate impression rows
    (same id, same timestamp, same placement) are collapsed and the collapsed count disclosed before frequency is
    computed.
- id: declared_before_running
  guard: The frequency cap and its window (campaign, week, day) are stated before the beyond-cap share is computed;
    a cap is never inferred from the data.
- id: wilson_not_wald
  guard: When the log is sampled, reach is scaled by the sampling rate and every share carries a Wilson interval
    at the sample size, not the scaled size.
- id: rank_test_when_skewed
  guard: The frequency distribution is reported with its median, p90 and p99, since a mean frequency hides the users
    who absorb most of the delivery.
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
  generator: avaloka.skills.datasets.reach_frequency:dataset
  seed: 20261129
  planted_truth:
  - id: reach
    kind: value
    description: planted reach = 3000
  - id: beyond_cap_share
    kind: value
    description: planted beyond_cap_share = 0.3
  - id: reach_3plus_share
    kind: value
    description: planted reach_3plus_share = 0.5
questions:
- How many unique households did the October campaign reach?
- What share of impressions were wasted past a frequency of ten?
- What was our effective 3+ reach on the video placements?
references:
- distributions
- descriptive statistics
---
## Use when

The question is about who saw a campaign and how often: "How many unique users did we
reach?", "What share of impressions went to users past the cap of ten?", "What is our
3+ reach?". Impression-level logs with a user-level identifier. Not for pricing or
inventory questions across placements (use `adtech_supply_demand`), not for whether
the campaign changed anything (use `campaign_pre_post` or `ab_test_readout`).

## Clarify first

- Which identifier counts as a reached unit (person, household, device, cookie).
- The frequency cap and its window, when the question mentions a cap.
- The campaign and date window when the log spans several.

## Method

1. `recipe:profile`; exact duplicate rows collapsed and counted.
2. Impressions per identifier in the window (SQL; sampled lane with the rate recorded).
3. Distribution: median, p90, p99 of frequency; the histogram.
4. Beyond-cap share = impressions to users past the cap, divided by all impressions,
   counting only the exposures above the cap.
5. 3+ reach share = users with ≥ 3 impressions / reached users; Wilson intervals on shares.

## Statistical guards

The `checks` list is the contract: say what the identifier is; state the cap and window;
scale and interval when sampled; show the tail not the mean; de-duplicate first.

## Report

Headline: "Reached <n> <identifier>s with median frequency <m> (p90 <q>); <s>% of
impressions were beyond the cap of <c>; 3+ reach <r>% (<interval>)." Then the
distribution table, the histogram, and caveats (identifier type, sampling, duplicates).
