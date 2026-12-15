---
name: heterogeneous-effects
version: '1.0'
status: planned
description: Find for whom an experiment worked by estimating the treatment effect by segment and by learned subgroups,
  so an average that hides a zero and a large effect is not reported as one number.
domain: econometrics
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
    - treatment
    - group
  - role: outcome
    hints:
    - spend
    - converted
    - revenue
    - retention
  - role: dimension
    hints:
    - segment
    - plan
    - region
    - channel
  optional:
  - role: measure
    hints:
    - tenure_months
    - age
    - prior_spend
  - role: unit_id
    hints:
    - user_id
    - customer_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: overall
  uses: recipe:ab_test
  lane: online
  after:
  - profile
- id: by_segment
  uses: primitive:statsmodels.OLS
  params:
    spec: y ~ arm × segment
    cov: HC1
  lane: online
  after:
  - overall
- id: learned_subgroups
  uses: primitive:uplift_estimate
  params:
    honest: true
    qini: true
  lane: online
  after:
  - by_segment
- id: multiplicity
  uses: primitive:statsmodels.stats.multitest.multipletests
  params:
    method: holm
  lane: online
  after:
  - learned_subgroups
checks:
- id: sample_ratio
  guard: The overall sample-ratio check from ab_test must pass before any subgroup is examined; a failed SRM stops
    the skill.
- id: declared_before_running
  guard: Segments named by the user are tested with an interaction model and Holm correction; segments found by
    the learner are reported as exploratory and never headlined.
- id: min_group_n
  guard: Every arm × segment cell has at least 100 rows, else the segment is merged or dropped with the count.
- id: grouped_cv
  guard: Subgroups are discovered on one half of the data and their effects estimated on the other half; an effect
    estimated on the discovery half is not reported.
- id: effect_size_reported
  guard: The overall effect is shown beside the subgroup effects so the reader sees what the average hides.
- id: causal_wording
  guard: Wording may say "effect" because arms were randomised; for learned subgroups the words are "estimated effect
    in this exploratory subgroup".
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
  generator: avaloka.skills.datasets.heterogeneous_effects:dataset
  seed: 20261129
  planted_truth:
  - id: segment_a_effect
    kind: value
    description: planted segment_a_effect = 0
  - id: segment_b_effect
    kind: value
    description: planted segment_b_effect = 8
questions:
- Did the new checkout lift conversion for mobile users only?
- Which customers should get the discount next time, based on the test?
- Was the 4% lift carried by one plan tier?
references:
- uplift modelling
- CATE
- experimental design
---
## Use when

An experiment ran and the question is not only whether it worked but for whom:
"The test lifted spend 4% overall; was that everyone or one segment?". Not for the
overall readout alone (`ab_test_readout`), not for observational data (use
`propensity_matching` and report effects by segment with its wording).

## Clarify first

- Which segments were specified before the test (they are tested; the rest is exploration).
- The outcome and the unit of randomisation.
- Whether a targeting policy is wanted (who to treat next time) or only the description.

## Method

1. `recipe:profile`, then `recipe:ab_test` for the overall effect and the SRM gate.
2. Interaction model arm × segment with robust errors; Holm correction across pre-specified segments.
3. Learned subgroups with honest splitting; effects estimated on the held-out half; a Qini curve for targeting value.

This skill is **planned**: step 3 is the missing primitive `causal.uplift_forest`.
Steps 1–2 run today through `ab_test_readout` with a segment dimension.

## Statistical guards

See `checks`: SRM first; pre-specified versus exploratory; cell sizes; honest
estimation; the average beside the split; experimental wording with the exploratory
qualifier.

## Report

Headline: "Overall effect <e> (<interval>); segment B <eb> (<interval>), segment A
<ea> (<interval>), Holm-adjusted." Table by segment, the Qini curve, the overall-versus-
segments figure, caveats.
