---
name: multiple-testing-correction
version: '1.0'
status: ready
description: Compare many metrics or segments at once and control the false discoveries, so a scan of forty differences
  does not report the two that would be significant by chance alone.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 46
- 24
roles:
  required:
  - role: dimension
    hints:
    - group
    - plant
    - variant
    - segment
  - role: measure
    hints:
    - metric_value
    - kpi
    - amount
    - rate
  optional:
  - role: item
    hints:
    - metric_name
    - kpi_name
    - sku
  - role: unit_id
    hints:
    - unit_id
    - order_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: family
  uses: sql:family
  params:
    enumerate: metric × comparison
    declare_family_size: true
  lane: online
  query: "SELECT {item} AS metric, count(DISTINCT {dimension}) AS groups, count(*) AS rows,\n       count(*) OVER\
    \ () AS family_size\nFROM t GROUP BY 1 ORDER BY 1\n"
  after:
  - profile
- id: per_test
  uses: primitive:scipy.stats.ttest_ind
  params:
    equal_var: false
  lane: sampled_online
  after:
  - family
- id: adjust
  uses: primitive:statsmodels.stats.multitest.multipletests
  params:
    methods:
    - fdr_bh
    - bonferroni
    alpha: 0.05
  lane: online
  after:
  - per_test
checks:
- id: multiple_testing_control
  guard: The number of tests in the family is counted and written down before any test runs; tests added afterwards
    re-run the correction over the whole family. Benjamini-Hochberg at FDR 0.05 is the default for a scan; Bonferroni
    is used when the question is confirmatory and says so. Raw and adjusted p-values are shown side by side; an
    unadjusted p-value is never the headline. The report states how many raw calls at 0.05 would be expected by
    chance alone (0.05 × family size) next to how many were observed.
- id: min_group_n
  guard: Each comparison has at least 30 rows per group; smaller ones are listed as not tested rather than tested
    and corrected.
- id: effect_size_reported
  guard: Every tested difference carries its Cohen's d and interval; the correction changes which rows are called,
    not the sizes.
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
  generator: avaloka.skills.datasets.multiple_testing_correction:dataset
  seed: 20261129
  planted_truth:
  - id: family_size
    kind: value
    description: planted family_size = 40
  - id: true_shifts
    kind: set
    description: planted true_shifts = ["m07", "m19", "m33"]
  - id: raw_calls_at_least
    kind: value
    description: planted raw_calls_at_least = 4
  - id: bh_recovers_exactly_truth
    kind: label
    description: planted bh_recovers_exactly_truth = true
  public:
  - name: UCI SECOM
    url: https://archive.ics.uci.edu/dataset/179/secom
    spdx: CC-BY-4.0
    attribution: McCann, M. & Johnston, A. (2008). SECOM. UCI Machine Learning Repository. doi:10.24432/C54305
questions:
- Which of these 40 process metrics differ between plant A and plant B?
- Which expense categories really changed quarter on quarter?
- Across all segments, where did the campaign move the needle?
references:
- multiple comparisons
- FDR
- two-sample t-test
---
## Use when

Many comparisons are made from one question: "Which of our 40 KPIs differ between
the two plants?", "Which expense categories moved?", "Which segments responded?".
One comparison: `two_sample_comparison`. Pairs within one factor:
`anova_group_differences` (Tukey already controls that family).

## Clarify first

- The full list of metrics or segments to be compared (the family), before testing.
- Whether the scan is exploratory (BH) or a pre-registered confirmation (Bonferroni).
- The two groups being compared, if the dimension has more.

## Method

1. `recipe:profile`; enumerate the family and record its size.
2. Welch's t-test per metric between the two groups (rank tests when skewed, as in
   `two_sample_comparison`); Cohen's d per metric.
3. Benjamini-Hochberg and Bonferroni adjustments over the whole family.
4. The expected count of chance calls at 0.05 beside the observed count.

## Statistical guards

See `checks`: family declared first; BH for discovery, Bonferroni for
confirmation; adjusted beside raw; minimum n per test; effect size per test; the
chance baseline stated.

## Report

Headline: "<k> of <family> metrics differ after FDR control at 5% (<raw> at
raw p < 0.05; <expected> expected by chance)." The table with raw and adjusted
p-values and effect sizes, the p-value histogram, and caveats (untested rows,
method).
