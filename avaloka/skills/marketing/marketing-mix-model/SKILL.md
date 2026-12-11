---
name: marketing-mix-model
version: '1.0'
status: planned
description: Attribute revenue to media channels over time with carry-over (adstock) and diminishing returns (saturation)
  fitted jointly, giving a response curve and ROI per channel with the seasonality held apart.
domain: marketing
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 42
roles:
  required:
  - role: timestamp
    hints:
    - week
    - date
  - role: measure
    hints:
    - revenue
    - sales
    - signups
    - spend_tv
    - spend_search
    - spend_social
  optional:
  - role: dimension
    hints:
    - region
    - market
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: trend_season
  uses: primitive:statsmodels.tsa.seasonal.STL
  params:
    period: 52
  lane: online
  after:
  - profile
- id: mmm_fit
  uses: primitive:mmm.adstock_saturation
  params:
    adstock: geometric
    saturation: hill
    regression: ridge
    decay_grid: true
  lane: online
  after:
  - trend_season
checks:
- id: min_periods
  guard: At least 104 weekly observations (two seasonal cycles) are required; fewer is a refusal because adstock
    and seasonality cannot be told apart.
- id: min_rows
  guard: A channel whose spend coefficient of variation is under 0.2 is reported as unidentifiable and gets no ROI.
- id: declared_before_running
  guard: Decay and saturation are fitted with the regression, not fixed by hand; the grid searched and the chosen
    values are printed.
- id: seasonality_detected
  guard: Seasonality and trend enter as controls so a channel that spends in peak season does not inherit the peak.
- id: collinearity_reported
  guard: Pairwise correlation above 0.8 between channels' adstocked spend is reported and the ROI interval widened
    by a ridge penalty chosen by cross-validation.
- id: causal_wording
  guard: The model is observational; ROI figures read as "associated with" and the report points to ab_test_readout
    or difference_in_differences for incrementality.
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
  generator: avaloka.skills.datasets.marketing_mix_model:dataset
  seed: 20261129
  planted_truth:
  - id: channels
    kind: set
    description: planted channels = ["tv", "search", "social"]
  - id: roi_order
    kind: set
    description: planted roi_order = ["search", "tv", "social"]
  - id: decay
    kind: set
    description: planted decay = [0.6, 0.2, 0.4]
questions:
- What did each channel contribute to revenue last year?
- Where is the next 10 % of budget best spent?
- How long does a TV burst keep working?
references:
- marketing mix modelling
- adstock
- seasonality
---
## Use when

The question is how much each media channel contributed to revenue over time
and where the next unit of budget should go: "Which channel has the best return?",
"Is TV still paying off after the first week?". Not for a single campaign's
before/after (`campaign_pre_post`) nor for user-level paths (`multitouch_attribution`).

## Clarify first

- The outcome (revenue, orders, signups) and the spend columns per channel.
- Whether price changes, promotions or stock-outs should enter as controls.
- The planning horizon for the response curves.

## Method

1. `recipe:profile`, then STL to hold seasonality and trend apart.
2. `mmm.adstock_saturation` (planned): geometric adstock per channel and a Hill
   saturation curve, fitted jointly with a ridge regression over a decay grid.
3. Response curves and ROI per channel at the observed spend and on a budget grid.

Until the primitive lands the skill reports a profile and the trend/season split
only, and says the attribution step is not available.

## Statistical guards

See `checks`: two seasonal cycles; identifiable spend variation; joint fitting;
seasonality controlled; collinearity reported; associational wording.

## Report

Headline: "<channel> returns <roi> per unit of spend with a <weeks>-week
carry-over; <channel> is saturating at current spend." ROI table with intervals,
fitted vs actual line, response curves, caveats.
