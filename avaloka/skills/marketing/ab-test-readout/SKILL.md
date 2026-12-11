---
name: ab-test-readout
version: '1.0'
status: ready
description: Read out a finished randomised test with the sample-ratio check first, one primary metric, an interval
  on the difference, power at the planned effect, and segment readouts that carry their own power.
domain: marketing
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 36
roles:
  required:
  - role: arm
    hints:
    - arm
    - variant
    - group
    - treatment
    - bucket
  - role: outcome
    hints:
    - converted
    - purchased
    - clicked
    - outcome
    - revenue
  optional:
  - role: unit_id
    hints:
    - user_id
    - visitor_id
  - role: dimension
    hints:
    - segment
    - device
    - plan
  - role: timestamp
    hints:
    - assigned_at
    - date
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: srm
  uses: primitive:scipy.stats.chi2_contingency
  params:
    expected: equal_split
    refuse_below_p: 0.001
  lane: online
  after:
  - profile
- id: readout
  uses: recipe:ab_test
  params:
    alpha: 0.05
    min_arm_n: 30
  lane: online
  after:
  - srm
- id: difference
  uses: primitive:statsmodels.stats.proportion.proportions_ztest
  params:
    interval: 95
  lane: online
  after:
  - readout
- id: power
  uses: primitive:statsmodels.stats.power.NormalIndPower
  params:
    effect: planned_mde_or_observed
    at: observed_n
  lane: online
  after:
  - difference
- id: segments
  uses: sql:segments
  params:
    per_segment_readout: true
    min_arm_n: 30
    own_power: true
  lane: online
  query: |
    SELECT {dimension}, {arm}, count(*) AS n, avg({outcome}) AS rate, var_samp({outcome}) AS variance
    FROM t WHERE {outcome} IS NOT NULL
    GROUP BY 1, 2
    HAVING count(*) >= $min_arm_n
    ORDER BY 1, 2
  after:
  - power
checks:
- id: sample_ratio
  guard: The arm counts are tested against the planned split with a chi-square; p below 0.001 is a sample-ratio
    mismatch and the readout is refused, not caveated.
- id: no_peeking
  guard: One metric was named before the readout; every other metric is secondary and labelled exploratory. The
    test ran to its planned size or date; a readout before that is labelled a peek and its p-value is not reported.
- id: min_group_n
  guard: An arm with fewer than 30 units is a refusal (the recipe's floor); segments are read out only where both
    arms have 30.
- id: power_declared
  guard: Power at the observed sample for the planned effect accompanies the result; below 0.8 is a small_n caveat
    and "no significant difference" is not read as "no difference".
- id: causal_wording
  guard: '"Effect" and "lift" are used because assignment was random; if the arm column was not randomly assigned
    the skill hands over to difference_in_differences.'
- id: duplicates
  guard: When an id exists, repeated rows per id are collapsed before testing and the collapse is disclosed.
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
  generator: avaloka.skills.datasets.ab_test_readout:dataset
  seed: 20261129
  planted_truth:
  - id: lift_pp
    kind: value
    description: planted lift_pp = 1.2
  - id: srm_passes
    kind: label
    description: planted srm_passes = true
  - id: powered
    kind: label
    description: planted powered = true
  - id: underpowered_segment
    kind: label
    description: planted underpowered_segment = "enterprise"
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- Did the new checkout lift conversion, and by how much?
- Was the test big enough to see the effect we planned for?
- Is the result the same for mobile users?
references:
- A/B analysis
- SRM
- peeking
- experimental design
---
## Use when

An experiment with random assignment has finished and the question is what
happened: "Did variant B lift conversion?", "Is the pricing-page test
significant for enterprise?". Before the test, `ab_test_design`. Without random
assignment, `difference_in_differences` or `campaign_pre_post`.

## Clarify first

- The planned split, size or end date, and the primary metric, if not recorded.
- Which value of the arm column is control.
- Whether a user id exists, so repeated rows can be collapsed to one unit.

## Method

1. Sample-ratio check against the planned split (chi-square); refuse below p 0.001.
2. `recipe:ab_test`: per-arm count, mean and variance; two-proportion z-test for a
   binary outcome, Welch's t otherwise; interval on the difference.
3. Power at the observed arm sizes for the planned effect (or the observed one when
   no plan exists, labelled post hoc).
4. Segment readouts where both arms have 30 units, each with its own power.

## Statistical guards

See `checks`: SRM first; one primary metric; fixed horizon, no peeking; the arm
floor; power beside every verdict; "effect" only because assignment was random;
one unit, one row.

## Report

Headline: "Treatment converted at <rate> vs <rate> control, a lift of <pp>
points (<interval>), p = <p>; power for the planned <mde> was <power>." Arms
table, the lift interval figure, segment table with power and small_n flags,
caveats.
