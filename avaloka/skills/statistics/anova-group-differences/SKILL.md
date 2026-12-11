---
name: anova-group-differences
version: '1.0'
status: ready
description: Test whether a measure differs across three or more groups, name which groups differ with a post-hoc
  test that controls the family error, and size the difference.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 46
roles:
  required:
  - role: measure
    hints:
    - defect_rate
    - cycle_time
    - yield
    - cost
    - score
  - role: dimension
    hints:
    - plant
    - line
    - region
    - team
    - supplier
  optional:
  - role: unit_id
    hints:
    - batch_id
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
    - median
    - stddev
  lane: online
  query: "SELECT {dimension} AS grp, count({measure}) AS n, avg({measure}) AS mean, median({measure}) AS median,\n\
    \       stddev_samp({measure}) AS sd\nFROM t WHERE {dimension} IS NOT NULL AND {measure} IS NOT NULL GROUP BY\
    \ 1 ORDER BY 1\n"
  after:
  - profile
- id: variance
  uses: primitive:scipy.stats.levene
  params:
    center: median
  lane: online
  after:
  - group_summary
- id: anova
  uses: primitive:scipy.stats.f_oneway
  lane: online
  after:
  - variance
- id: rank_test
  uses: primitive:scipy.stats.kruskal
  lane: online
  after:
  - anova
- id: posthoc
  uses: primitive:statsmodels.stats.multicomp.pairwise_tukeyhsd
  params:
    alpha: 0.05
  lane: online
  after:
  - rank_test
checks:
- id: exactly_two_groups
  guard: The dimension has three or more values with data; two groups is the two_sample_comparison skill.
- id: min_group_n
  guard: Every group has at least 20 rows; smaller groups are listed and excluded from the test, never silently
    pooled.
- id: welch_not_student
  guard: Levene's test (median-centred) is run first; when it rejects at 0.01 the Kruskal-Wallis result leads and
    the F-test is secondary.
- id: multiple_testing_control
  guard: Pairs are compared with Tukey HSD at family alpha 0.05, never with repeated two-sample t-tests.
- id: effect_size_reported
  guard: Omega-squared accompanies the F statistic; a p-value is never reported alone.
- id: causal_wording
  guard: Groups were observed, not assigned, so the report says "differs across", never "caused".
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
  generator: avaloka.skills.datasets.anova_group_differences:dataset
  seed: 20261129
  planted_truth:
  - id: odd_group
    kind: label
    description: planted odd_group = "P3"
  - id: shift
    kind: value
    description: planted shift = 3.0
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
- Do defect rates differ between our five plants?
- Which region's average ticket is different from the rest?
- Is cycle time the same across the four production lines?
references:
- ANOVA
- post-hoc comparisons
- Kruskal-Wallis
- multiple comparisons
---
## Use when

One measure, three or more groups, and the question is whether they differ and
which ones: "Do defect rates differ across our five plants, and which plant is
the outlier?". Two groups: `two_sample_comparison`. Many metrics at once:
`multiple_testing_correction`. A count or share rather than a measure:
`proportion_comparison`.

## Clarify first

- Which column is the measure, and which groups it.
- Whether groups below the minimum size should be dropped or merged into "other".
- Whether rows are independent (a batch measured on several lines is not).

## Method

1. `recipe:profile`; per-group count, mean, median and standard deviation in SQL.
2. Levene's test on the group variances.
3. One-way ANOVA (F) and Kruskal-Wallis (H); the variance check decides which leads.
4. Tukey HSD over all pairs at family alpha 0.05.
5. Omega-squared from the ANOVA table as the effect size.

## Statistical guards

See `checks`: three or more groups; twenty rows each; variance tested, rank test
leads when it fails; Tukey, not pairwise t; omega-squared beside F; associational
wording.

## Report

Headline: "<measure> differs across <dimension> (<test>, p = <p>, ω² = <w>);
<odd group> is <higher|lower> than every other group." Then the group table, the
significant pairs with their mean differences and intervals, a boxplot, and
caveats (which test led, excluded groups).
