---
name: campaign-pre-post
version: '1.0'
status: ready
description: Compare the weeks after a launch with the weeks before, against the same weeks a year earlier as the
  seasonal control, and report the adjusted change as an association unless a control group exists.
domain: marketing
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 37
roles:
  required:
  - role: timestamp
    hints:
    - week
    - date
    - day
  - role: measure
    hints:
    - signups
    - orders
    - revenue
    - visits
  optional:
  - role: arm
    hints:
    - launched
    - campaign_live
    - treated
  - role: location
    hints:
    - region
    - market
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: raw_change
  uses: recipe:compare_periods
  params:
    grain: week
  lane: online
  after:
  - profile
- id: seasonal_control
  uses: sql:seasonal_control
  params:
    same_windows_shifted: 52_weeks
  lane: online
  query: |
    SELECT 'pre_last_year' AS window, sum({measure}) AS total
    FROM t WHERE {timestamp} >= $pre_start - INTERVAL 52 WEEK AND {timestamp} < $launch - INTERVAL 52 WEEK
    UNION ALL
    SELECT 'post_last_year', sum({measure})
    FROM t WHERE {timestamp} >= $launch - INTERVAL 52 WEEK AND {timestamp} < $post_end - INTERVAL 52 WEEK
  after:
  - raw_change
checks:
- id: declared_before_running
  guard: Pre and post windows have the same length, at least four weeks each, and whole weeks; the launch week itself
    is assigned to post and the report says so.
- id: seasonality_detected
  guard: When at least 13 months of history exist the same windows one year earlier are the control and the adjusted
    change is the headline; with less history only the raw change is reported, labelled unadjusted.
- id: effect_size_reported
  guard: The difference of percentage changes and the ratio of growth factors are both printed; they differ when
    the seasonal change is large.
- id: causal_wording
  guard: Without a control group the wording is "rose after", never "caused"; with one, the skill hands over to
    difference_in_differences. The user is asked what else changed in the post window (price, product, press), and
    the answer is recorded as a caveat.
- id: period_completeness
  guard: Missing weeks in either window are a refusal (the compare_periods gate), not an interpolation.
outputs:
- metric
- chart
- table
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.campaign_pre_post:dataset
  seed: 20261129
  planted_truth:
  - id: raw_lift_pct
    kind: value
    description: planted raw_lift_pct = 22
  - id: seasonal_lift_pct
    kind: value
    description: planted seasonal_lift_pct = 15
  - id: adjusted_lift_pct
    kind: value
    description: planted adjusted_lift_pct = 7
  - id: wording
    kind: label
    description: planted wording = "associational"
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Did signups rise after the launch, allowing for the season?
- Compare the six weeks before and after the rebrand.
- Is the post-campaign lift bigger than last year's spring bump?
references:
- pre-post with seasonal control
- period comparison
- seasonal comparison
---
## Use when

Something launched on a date for everyone and the question is whether the
metric moved: "Did the campaign work?", "Signups are up 22 % since launch — is
that us or the season?". With a group that did not get the change, use
`difference_in_differences`; with random assignment, `ab_test_readout`.

## Clarify first

- The launch date (or the flag column) and the window length.
- Whether a year of history exists for the seasonal control.
- What else changed in the post window.

## Method

1. Equal pre and post windows around the launch; `recipe:compare_periods` for
   the raw change.
2. The same two windows shifted back 52 weeks: their change is the seasonal
   control.
3. Adjusted change as the difference of the two percentage changes and as the
   ratio of growth factors.

## Statistical guards

See `checks`: equal whole-week windows; seasonal control when history allows;
both adjustments; no cause without a control; concurrent changes asked;
period gaps refuse.

## Report

Headline: "<measure> rose <raw>% after <date>; the same weeks last year rose
<seasonal>%, so the change beyond the season is about <adjusted> points. This
is an association." Line chart of both years, windows table, caveats.
