---
name: multitouch-attribution
version: '1.0'
status: ready
description: Split conversion credit across the channels on each converting path by last touch, first touch and
  the Shapley value of the counting game, and say plainly that none of them is incremental lift.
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
  - role: unit_id
    hints:
    - journey_id
    - user_id
    - lead_id
  - role: dimension
    hints:
    - channel
    - source
    - medium
    - touchpoint
  - role: timestamp
    hints:
    - touch_time
    - timestamp
    - event_time
  optional:
  - role: outcome
    hints:
    - converted
    - purchased
  - role: measure
    hints:
    - revenue
    - order_value
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: paths
  uses: sql:paths
  params:
    order_by: time
    dedupe_consecutive: true
    converting_only: true
  lane: online
  query: "WITH ordered AS (\n  SELECT {unit_id}, {dimension}, {timestamp},\n         lag({dimension}) OVER (PARTITION\
    \ BY {unit_id} ORDER BY {timestamp}) AS prev_channel,\n         max({outcome}) OVER (PARTITION BY {unit_id})\
    \ AS converted\n  FROM t)\nSELECT {unit_id}, list({dimension} ORDER BY {timestamp}) AS path\nFROM ordered\n\
    WHERE converted = 1 AND (prev_channel IS NULL OR prev_channel <> {dimension})\nGROUP BY 1\n"
  after:
  - profile
checks:
- id: scope_limit_stated
  guard: Credit is split over paths that converted; impressions without a click are excluded unless the user asks
    for view-through, and the exclusion is stated. Exact Shapley is computed for at most six channels; more channels
    are grouped by the user or the skill refuses the Shapley step and reports rule-based models only. In the counting
    game (a coalition is worth the conversions whose channels it contains) the Shapley value equals the equal split
    per path; the report says so and does not present them as two findings.
- id: min_rows
  guard: Fewer than 200 converting paths is a refusal; shares from fewer are not stable to a few points.
- id: causal_wording
  guard: Attribution shares are descriptive credit, never incremental lift; the report names ab_test_readout and
    difference_in_differences for lift and never uses "caused" or "drove".
- id: declared_before_running
  guard: The lookback window that bounds a path (30 days unless asked) is printed with the share of touches it dropped.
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
  generator: avaloka.skills.datasets.multitouch_attribution:dataset
  seed: 20261129
  planted_truth:
  - id: shapley_top
    kind: label
    description: planted shapley_top = "email"
  - id: last_touch_top
    kind: label
    description: planted last_touch_top = "search"
  - id: shapley_share_email
    kind: value
    description: planted shapley_share_email = 0.45
  - id: last_touch_share_search
    kind: value
    description: planted last_touch_share_search = 0.75
  public:
  - name: UCI Online Shoppers Purchasing Intention
    url: https://archive.ics.uci.edu/dataset/468/online+shoppers+purchasing+intention+dataset
    spdx: CC-BY-4.0
    attribution: Sakar, C. & Kastro, Y. (2018). Online Shoppers Purchasing Intention Dataset. UCI Machine Learning
      Repository. doi:10.24432/C5F88Q
questions:
- How should we split conversion credit between search, email and social?
- Does last-click undervalue our email programme?
- What share of conversions had more than one channel on the path?
references:
- attribution
- Shapley
- association vs causation
---
## Use when

Users touch several channels before converting and the question is how to share
the credit: "Which channel gets credit for our conversions?", "Does email
matter if search closes the sale?". For whether a channel *adds* conversions,
use `ab_test_readout` (holdout) or `difference_in_differences`; for channel
budgets over time, `marketing_mix_model`.

## Clarify first

- The lookback window and whether view-through impressions count as touches.
- Whether to credit conversions (count) or revenue.
- How to group channels if there are more than six.

## Method

1. Order touches by time within each id, drop consecutive repeats, keep converting paths.
2. Last touch, first touch and equal (linear) split per path.
3. Shapley value of the counting game: a coalition of channels is worth the number
   of converting paths whose channel set it contains. With this game the Shapley
   value equals the linear split — the skill reports it once and says why. The
   conversion-rate game (Shao–Li) needs non-converting paths and is a follow-up.

## Statistical guards

See `checks`: converting paths only; at most six channels for exact Shapley;
the counting-game equality stated; a 200-path floor; descriptive not incremental;
lookback printed.

## Report

Headline: "Last touch gives <channel> <share> of credit; splitting credit across
every channel on the path (Shapley/linear) gives <channel> <share>. Neither is
lift." Shares table by model, a stacked bar per model, caveats.
