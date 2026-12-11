---
name: defect-rate-comparison
version: '1.0'
status: ready
description: Compare a defect or failure rate across plants, lines or suppliers with Wilson intervals, an omnibus
  test first, and pairwise comparisons corrected for multiplicity.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 46
roles:
  required:
  - role: outcome
    hints:
    - defect
    - defective
    - failed
    - rejected
    - scrap
  - role: dimension
    hints:
    - plant
    - line
    - supplier
    - shift
    - machine
  optional:
  - role: timestamp
    hints:
    - inspection_date
    - produced_at
  - role: measure
    hints:
    - units_inspected
    - sample_size
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: rates
  uses: sql:rates
  params:
    aggregates:
    - count
    - sum_defects
    by: dimension
  lane: online
  query: |
    SELECT {dimension} AS plant, count(*) AS inspected, sum(CAST({outcome} AS INTEGER)) AS defects,
           sum(CAST({outcome} AS INTEGER)) * 1.0 / count(*) AS defect_rate
    FROM t
    GROUP BY 1
    ORDER BY defect_rate
  after:
  - profile
- id: intervals
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
    alpha: 0.05
  lane: online
  after:
  - rates
- id: omnibus
  uses: primitive:statsmodels.stats.proportion.proportions_chisquare
  lane: online
  after:
  - intervals
- id: pairwise
  uses: primitive:statsmodels.stats.proportion.proportions_ztest
  params:
    against: best_group
  lane: online
  after:
  - omnibus
- id: correction
  uses: primitive:statsmodels.stats.multitest.multipletests
  params:
    method: holm
  lane: online
  after:
  - pairwise
checks:
- id: wilson_not_wald
  guard: Each group's rate carries a Wilson interval; a Wald interval is never shown because it collapses at small
    counts.
- id: min_group_n
  guard: A group with fewer than 100 inspected units or fewer than 5 defects is shown with its interval but excluded
    from the pairwise tests.
- id: multiple_testing_control
  guard: Pairwise comparisons are run only when the omnibus chi-square rejects at 0.05; otherwise the report says
    the groups are not distinguishable. Pairwise p-values are Holm-adjusted (or Benjamini-Hochberg when asked) and
    the method is printed beside them.
- id: exposure_offset
  guard: The rate denominator is units inspected, not units produced, whenever an inspection sample column exists.
- id: causal_wording
  guard: Plants differ in product mix and inspection practice; the report says a plant's rate is "higher", never
    that the plant "causes" defects.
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
  generator: avaloka.skills.datasets.defect_rate_comparison:dataset
  seed: 20261129
  planted_truth:
  - id: odd_plant
    kind: label
    description: planted odd_plant = "P3"
  - id: odd_rate
    kind: value
    description: planted odd_rate = 0.045
  - id: base_rate
    kind: value
    description: planted base_rate = 0.02
  - id: significant_pairs
    kind: value
    description: planted significant_pairs = 4
  public:
  - name: UCI Steel Plates Faults
    url: https://archive.ics.uci.edu/dataset/198/steel+plates+faults
    spdx: CC-BY-4.0
    attribution: Buscema, M., Terzi, S. & Tastle, W. (2010). Steel Plates Faults. UCI Machine Learning Repository.
      doi:10.24432/C5J88N
questions:
- Is plant 3's scrap rate really higher than the others?
- Which suppliers have a higher lot-rejection rate, after correcting for the number of comparisons?
- Do the three shifts differ in first-pass yield?
references:
- process comparison
- proportions
- Wilson interval
- multiple comparisons
---
## Use when

One binary outcome rate across several named groups: "Do the five plants differ in
defect rate, and which differences are real?", "Which supplier's lots fail
inspection most?". Not for two groups of a continuous measure (`two_sample_comparison`),
not for a combination of factors (`late_delivery_root_cause`), not for a rate over
time (`spc_control_charts`).

## Clarify first

- The denominator: units inspected or units produced, and whether inspection is sampled.
- Which column is the defect flag when a file has both "rework" and "scrap".
- Whether shifts or periods should be pooled or compared separately.

## Method

1. `recipe:profile` for the flag and the group column.
2. Inspected and defective counts per group in SQL; rate per group.
3. Wilson 95% interval for each group.
4. Omnibus chi-square across groups (`proportions_chisquare`).
5. If it rejects: two-proportion z-tests of every group against the best (lowest) group,
   Holm-adjusted, with the adjusted p-values shown.

## Statistical guards

See `checks`: Wilson intervals; groups too small to test are shown, not tested; the
omnibus test gates the pairwise ones; the correction method is named; the denominator
is inspected units; associational wording.

## Report

Headline: "<plant> runs at <rate> (<interval>) against <base> elsewhere; the omnibus
test rejects (p = <p>) and <k> of <m> pairwise differences survive Holm." Then the
rate table with intervals, an interval chart, the adjusted pairwise table and caveats.
