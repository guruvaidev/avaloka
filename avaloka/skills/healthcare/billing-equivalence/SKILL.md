---
name: billing-equivalence
version: '1.0'
status: ready
description: Show whether billed charges are the same across conditions, departments or sites within a stated margin,
  with small patient cells suppressed, so a flat result is reported as a finding.
domain: healthcare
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
    - charge
    - cost
    - total_charges
    - payment
  - role: dimension
    hints:
    - condition
    - diagnosis
    - department
    - hospital
    - drg
    - payer
  optional:
  - role: unit_id
    hints:
    - patient_id
    - encounter_id
    - visit_id
  - role: timestamp
    hints:
    - admission_date
    - discharge_date
    - date
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: describe
  uses: recipe:describe
  lane: online
  after:
  - profile
- id: group_summary
  uses: sql:group_summary
  params:
    aggregates:
    - count
    - mean
    - median
    - stddev
    by:
    - dimension
  lane: online
  query: 'WITH enc AS (SELECT {unit_id}, {dimension}, sum({measure}) AS charge FROM t GROUP BY 1, 2)

    SELECT {dimension} AS grp, count(*) AS n, avg(charge) AS mean, median(charge) AS median, stddev_samp(charge)
    AS sd

    FROM enc GROUP BY 1 ORDER BY 1

    '
  after:
  - describe
- id: pairwise_tost
  uses: primitive:statsmodels.stats.weightstats.ttost_ind
  params:
    usevar: unequal
    margin_percent: 5
  lane: online
  after:
  - group_summary
- id: omnibus
  uses: primitive:scipy.stats.kruskal
  lane: online
  after:
  - pairwise_tost
- id: suppression
  uses: sql:suppression
  params:
    min_cell: 11
  lane: online
  query: 'SELECT {dimension} AS grp, count(DISTINCT {unit_id}) AS n

    FROM t GROUP BY 1 HAVING count(DISTINCT {unit_id}) < 11

    '
  after:
  - omnibus
checks:
- id: equivalence_margin_declared
  guard: The equivalence margin is stated before the test in dollars and as a percent of the pooled mean (5% by
    default); the report prints both. "Billing is the same across <groups>" is claimed only when every pairwise
    TOST rejects non-equivalence at alpha 0.05; a non-significant Kruskal-Wallis alone is reported as inconclusive.
- id: small_cell_suppression
  guard: Any group with fewer than 11 patients is suppressed from the published table and excluded from the verdict,
    following the common public-health small-cell rule.
- id: duplicates
  guard: When an encounter or patient id exists, charges are summed to one row per id before testing so line items
    do not multiply the sample.
- id: rank_test_when_skewed
  guard: Charges are right-skewed; the median and the mean are both shown and the Kruskal-Wallis test is the omnibus
    check because it does not assume normality.
- id: effect_size_reported
  guard: The headline gives the spread of group means as a percent of the pooled mean, so a 2.6% spread reads as
    what it is rather than as a dollar figure without scale.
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
  generator: avaloka.skills.datasets.billing_equivalence:dataset
  seed: 20261129
  planted_truth:
  - id: conditions
    kind: value
    description: planted conditions = 6
  - id: spread_percent
    kind: value
    description: planted spread_percent = 2.6
  - id: margin_percent
    kind: value
    description: planted margin_percent = 5.0
  - id: all_pairs_equivalent
    kind: label
    description: planted all_pairs_equivalent = true
  - id: kruskal_significant
    kind: label
    description: planted kruskal_significant = false
  public:
  - name: UCI Diabetes 130-US Hospitals
    url: https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008
    spdx: CC-BY-4.0
    attribution: Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999-2008.
      UCI Machine Learning Repository. doi:10.24432/C5230J
questions:
- Is average billing the same across our six most common conditions?
- Do the three hospitals charge the same for the same DRG, within 5%?
- Are charges equivalent across payers for this procedure?
references:
- equivalence
- cost comparison
- equivalence testing (TOST)
---
## Use when

A finance or clinical team asks whether charges differ by condition, department or
site and the honest answer may be "no": "Do the six top conditions bill differently?".
The generic version without patient-cell rules is `equivalence_test`; for showing a
difference use `anova_group_differences`.

## Clarify first

- The margin, if the organisation's threshold for "different" is not 5%.
- Whether charges are per encounter or per line item (then they are summed per encounter).
- Which groups to include; groups with fewer than 11 patients will not be published.

## Method

1. `recipe:profile` and `recipe:describe`; sum charges per encounter.
2. Per-group count, mean, median, standard deviation; suppress groups under 11.
3. Pairwise TOST (Welch) at ±margin; the verdict needs every pair to pass.
4. Kruskal-Wallis as the omnibus check across groups.
5. Spread of means as a percent of the pooled mean, drawn against the margin.

## Statistical guards

See `checks`: margin first; TOST decides; small cells suppressed; one row per encounter;
skew acknowledged; spread in percent.

## Report

Headline: "Mean billing across <k> conditions spans <low> to <high>, a <spread>% spread,
within the ±<margin>% margin; every pairwise TOST passes (max p = <p>), Kruskal-Wallis
p = <p_kw>." Group table, spread-versus-margin figure, boxplot, caveats (suppressed
groups, encounters summed).
