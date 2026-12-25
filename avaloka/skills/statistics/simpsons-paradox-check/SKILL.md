---
name: simpsons-paradox-check
version: '1.0'
status: ready
description: Before reporting that one group has a higher rate, re-run the comparison within every candidate confounder
  and say whether the direction reverses or shrinks once the mix is held constant.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 6
- 75
roles:
  required:
  - role: outcome
    hints:
    - converted
    - approved
    - success
    - churned
    - late
    - readmitted
  - role: dimension
    hints:
    - group
    - channel
    - region
    - plant
    - variant
    - team
  optional:
  - role: segment
    hints:
    - segment
    - tier
    - size
    - product
    - department
    - severity
  - role: unit_id
    hints:
    - customer_id
    - order_id
    - patient_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: overall
  uses: sql:overall
  params:
    aggregates:
    - count
    - rate
    by:
    - dimension
  lane: online
  query: 'SELECT {dimension} AS grp, count(*) AS n, avg(CAST({outcome} AS DOUBLE)) AS rate FROM t GROUP BY 1 ORDER
    BY 1

    '
  after:
  - profile
- id: candidate_confounders
  uses: recipe:segment
  lane: online
  after:
  - overall
- id: stratified
  uses: sql:stratified
  params:
    aggregates:
    - count
    - rate
    by:
    - dimension
    - confounder
  lane: online
  query: "SELECT {dimension} AS grp, {segment} AS stratum, count(*) AS n, avg(CAST({outcome} AS DOUBLE)) AS rate,\n\
    \       count(*) * 1.0 / sum(count(*)) OVER (PARTITION BY {dimension}) AS mix_share\nFROM t GROUP BY 1, 2 ORDER\
    \ BY 1, 2\n"
  after:
  - candidate_confounders
- id: standardised
  uses: sql:standardised
  params:
    weights: pooled_stratum_share
  lane: online
  query: "WITH w AS (SELECT {segment} AS stratum, count(*) * 1.0 / (SELECT count(*) FROM t) AS pooled_share FROM\
    \ t GROUP BY 1),\n     s AS (SELECT {dimension} AS grp, {segment} AS stratum, avg(CAST({outcome} AS DOUBLE))\
    \ AS rate FROM t GROUP BY 1, 2)\nSELECT s.grp, sum(s.rate * w.pooled_share) AS standardised_rate\nFROM s JOIN\
    \ w USING (stratum) GROUP BY 1 ORDER BY 1\n"
  after:
  - stratified
checks:
- id: overlap_balance
  guard: The stratified comparison runs for every categorical column with 2 to 12 levels whose level mix differs
    between the compared groups; it is not optional when such a column exists. "Reversal" is reported only when
    the within-stratum direction is the same in every retained stratum and opposite to the overall direction; a
    mixed picture is reported as "mixed", not as a paradox. Alongside the crude rates the report gives direct-standardised
    rates using the pooled stratum shares as weights, so the reader has a mix-adjusted comparison. The share of
    each stratum within each group is tabulated; a reversal is only convincing when the reader can see the mix that
    produced it.
- id: min_group_n
  guard: A stratum with fewer than 30 rows in either group is excluded from the reversal verdict and listed; a verdict
    never rests on tiny cells.
- id: causal_wording
  guard: Holding one confounder constant does not make the comparison causal; the report says "after adjusting for
    <column>", never "the effect of".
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
  generator: avaloka.skills.datasets.simpsons_paradox_check:dataset
  seed: 20261129
  planted_truth:
  - id: overall_higher
    kind: label
    description: planted overall_higher = "A"
  - id: within_strata_higher
    kind: label
    description: planted within_strata_higher = "B"
  - id: confounder
    kind: label
    description: planted confounder = "deal_size"
  - id: reversal
    kind: label
    description: planted reversal = true
  public:
  - name: UCI Adult
    url: https://archive.ics.uci.edu/dataset/2/adult
    spdx: CC-BY-4.0
    attribution: Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20
questions:
- Is the West region really converting better than the East, or is it the deal mix?
- Does the new onboarding have a higher completion rate once we account for plan tier?
- Why is the readmission rate lower at hospital A when every department says it is higher?
references:
- confounding
- Simpson's paradox
- contingency tables
---
## Use when

A rate comparison between two groups is about to be reported and the data hold another
column that could explain it by mix alone: "Does the West convert better than the
East?" when the West sells mostly small deals. Run it before `proportion_comparison`
or `chi_square_independence` headlines go out, and whenever a leading question
("surely A is better") is being answered.

## Clarify first

- Which comparison is the one being checked (group column and the two values).
- Which columns are plausible confounders; by default every low-cardinality categorical
  column is tried and the one that changes the picture most is reported.
- The unit (row or id).

## Method

1. Crude rates per group.
2. For each candidate confounder: rate per group within each stratum; stratum shares
   per group (the mix table).
3. Direct standardisation: each group's stratum rates weighted by the pooled stratum
   shares.
4. Verdict per confounder: same direction, shrunk, mixed, or reversed.

## Statistical guards

See `checks`: always run when a candidate exists; thirty rows per stratum per group;
"reversal" requires unanimity across strata; standardised rates beside crude; mix table
shown; adjusting is not causal.

## Report

Headline: "Overall <A> converts at <rate_A> vs <B> <rate_B>, but within every
<confounder> level <B> is higher; standardised rates <std_A> vs <std_B>." Then the
crude-versus-stratified table, the mix table, a stacked bar of mix by group and caveats.
