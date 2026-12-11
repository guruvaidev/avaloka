---
name: equivalence-test
version: '1.0'
status: ready
description: Show that two groups are the same within a margin declared in business units, using two one-sided tests,
  so "no difference" is a finding and not the absence of one.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 51
roles:
  required:
  - role: measure
    hints:
    - billing_amount
    - cost
    - charge
    - duration
    - price
    - score
  - role: dimension
    hints:
    - condition
    - group
    - plant
    - supplier
    - region
    - variant
  optional:
  - role: unit_id
    hints:
    - patient_id
    - customer_id
    - order_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: group_summary
  uses: sql:group_summary
  params:
    aggregates:
    - count
    - mean
    - stddev
  lane: online
  query: 'SELECT {dimension} AS grp, count({measure}) AS n, avg({measure}) AS mean, stddev_samp({measure}) AS sd

    FROM t WHERE {dimension} IS NOT NULL AND {measure} IS NOT NULL GROUP BY 1 ORDER BY 1

    '
  after:
  - profile
- id: descriptives
  uses: primitive:statsmodels.stats.weightstats.DescrStatsW
  lane: online
  after:
  - group_summary
- id: tost
  uses: primitive:statsmodels.stats.weightstats.ttost_ind
  params:
    usevar: unequal
    margin: declared
  lane: online
  after:
  - descriptives
- id: classical
  uses: primitive:scipy.stats.ttest_ind
  params:
    equal_var: false
  lane: online
  after:
  - tost
checks:
- id: equivalence_margin_declared
  guard: The equivalence margin is fixed in the measure's units (or as a percent of the pooled mean) before any
    test runs and is printed in the report; a margin chosen after seeing the data is a refusal. "No difference"
    may be claimed only when both one-sided tests reject at alpha 0.05; a non-significant classical t-test is reported
    as "inconclusive", never as equivalence. The 90% interval on the mean difference is drawn against the ±margin
    so the reader sees how much room there was.
- id: min_group_n
  guard: Each group has at least 30 rows; with fewer the test is not run and the counts are reported.
- id: welch_not_student
  guard: The TOST uses unequal variances (Welch); equal variances are never assumed.
- id: duplicates
  guard: When an id column exists, repeated ids within a group are collapsed to one row per id; the collapse is
    disclosed.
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
  generator: avaloka.skills.datasets.equivalence_test:dataset
  seed: 20261129
  planted_truth:
  - id: margin_percent
    kind: value
    description: planted margin_percent = 3.0
  - id: spread_percent
    kind: value
    description: planted spread_percent = 0.8
  - id: equivalent
    kind: label
    description: planted equivalent = true
  - id: classical_significant
    kind: label
    description: planted classical_significant = false
  public:
  - name: UCI Diabetes 130-US Hospitals
    url: https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008
    spdx: CC-BY-4.0
    attribution: Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999-2008.
      UCI Machine Learning Repository. doi:10.24432/C5230J
questions:
- Is average billing the same for the six top conditions, within 3%?
- Do the two packaging lines produce the same fill weight, within 2 g?
- Is handling time equivalent between the two call centres, within 30 seconds?
references:
- equivalence testing (TOST)
- equivalence
- two-sample t-test
---
## Use when

The question is whether two things are the same, not whether they differ: "Do the two
suppliers deliver the same unit cost?", "Is billing the same across conditions?". Use it
whenever the business answer "no difference" would be acted on. Not for showing a
difference (use `two_sample_comparison`); for the healthcare framing with small-cell
suppression use `billing_equivalence`.

## Clarify first

- The margin: how far apart two means may be and still count as the same, in the
  measure's units or as a percent. Without it the skill asks and does not run.
- Which two groups, when the dimension has more than two (every pair is tested, with
  the max-versus-min pair as the headline).
- Whether an id is the unit.

## Method

1. `recipe:profile` for roles and counts; per-group mean, standard deviation and n.
2. Two one-sided t-tests (Welch) against −margin and +margin; the TOST p-value is the
   larger of the two.
3. The classical Welch t-test alongside, labelled as what it is.
4. A 90% interval on the mean difference drawn against the margin.

## Statistical guards

See `checks`: margin first, TOST decides equivalence, a non-significant t never does,
thirty rows per group, Welch variances, interval shown against the margin, ids collapsed.

## Report

Headline: "<group A> and <group B> are equivalent within ±<margin>: mean difference
<difference> (90% interval <lo>, <hi>), TOST p = <p>." When TOST fails and the t-test is
also non-significant: "inconclusive at this sample size", with the interval width.
