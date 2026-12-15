---
name: two-sample-comparison
version: '1.0'
status: ready
description: Decide whether a measure differs between two groups, with the test chosen by the data's shape, an effect
  size, and an interval on the difference.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 46
- 51
roles:
  required:
  - role: measure
    hints:
    - amount
    - duration
    - cost
    - score
    - cycle_time
    - charge
  - role: dimension
    hints:
    - group
    - plant
    - region
    - variant
    - segment
    - condition
  optional:
  - role: unit_id
    hints:
    - customer_id
    - patient_id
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
    \       stddev_samp({measure}) AS sd, quantile_cont({measure}, 0.05) AS p05, quantile_cont({measure}, 0.95)\
    \ AS p95\nFROM t WHERE {dimension} IS NOT NULL AND {measure} IS NOT NULL GROUP BY 1 ORDER BY 1\n"
  after:
  - profile
- id: shape
  uses: primitive:scipy.stats.shapiro
  params:
    max_n: 5000
  lane: online
  after:
  - group_summary
- id: variance
  uses: primitive:scipy.stats.levene
  lane: online
  after:
  - shape
- id: welch
  uses: primitive:scipy.stats.ttest_ind
  params:
    equal_var: false
  lane: online
  after:
  - variance
- id: rank_test
  uses: primitive:scipy.stats.mannwhitneyu
  params:
    alternative: two-sided
  lane: online
  after:
  - welch
- id: interval
  uses: primitive:scipy.stats.bootstrap
  params:
    statistic: mean_difference
    n_resamples: 2000
  lane: online
  after:
  - rank_test
checks:
- id: exactly_two_groups
  guard: The dimension has exactly two non-null values after trimming; more than two is the ANOVA skill, one is
    a refusal.
- id: min_group_n
  guard: Each group has at least 30 rows, else report the counts and refuse the test.
- id: duplicates
  guard: When an id column exists, repeated ids within a group are collapsed to one row per id before testing; the
    collapse is disclosed.
- id: welch_not_student
  guard: Variances are never assumed equal; Welch's t is the parametric test and Levene's p is reported, not used
    to switch tests.
- id: rank_test_when_skewed
  guard: When either group's skew exceeds 2 or Shapiro's p is under 0.01 at n ≤ 5000, Mann-Whitney is the headline
    and Welch is the secondary.
- id: effect_size_reported
  guard: Cohen's d (pooled) and the median difference accompany the p-value; a p-value is never reported alone.
- id: causal_wording
  guard: Groups were not randomly assigned, so the report says "differs between", never "caused" or "effect".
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
  generator: avaloka.skills.datasets.two_sample_comparison:dataset
  seed: 20261129
  planted_truth:
  - id: higher_group
    kind: label
    description: planted higher_group = "B"
  - id: mean_difference
    kind: value
    description: planted mean_difference = 4.0
  - id: skewed
    kind: label
    description: planted skewed = true
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- Is the average claim larger in the North than the South?
- Do weekend orders take longer to ship than weekday orders?
- Is billed charge different for condition X versus condition Y?
references:
- two-sample t-test
- Mann-Whitney
- distributions
- robust statistics
---
## Use when

The question names one measure and two groups and asks whether they differ:
"Is cycle time longer at plant B than plant A?", "Do self-serve customers spend less
than assisted ones?". Not for an experiment with assignment (use `ab_test_readout`),
not for three or more groups (use `anova_group_differences`), not for before/after
on the same units (use `paired_comparison`).

## Clarify first

- Which column is the measure, if more than one numeric column fits the words.
- Which two values of the dimension are being compared, when it has more than two.
- Whether rows are the unit or an id is (repeated measures per customer change the test).

## Method

1. `recipe:profile` for roles, nulls and row count.
2. Per-group count, mean, median, standard deviation and the 5th/95th percentiles in SQL.
3. Shape: skew per group; Shapiro-Wilk on at most 5,000 rows per group.
4. Welch's t-test (unequal variances) for the mean difference; Mann-Whitney U for the
   distributional shift. Which is the headline is decided by the shape check, by code.
5. A bootstrap percentile interval (2,000 resamples) on the difference of means, and
   the difference of medians as a point figure.
6. Cohen's d from the pooled standard deviation.

## Statistical guards

The `checks` list is the contract. In words: two groups only; thirty rows each;
collapse repeated ids before testing; Welch always, never Student's t; rank test
leads when the data are skewed; effect size beside every p-value; the wording is
associational because the groups were observed, not assigned.

## Report

Headline: "<measure> is higher for <group> by <difference> (<interval>), <test>,
p = <p>; Cohen's d = <d>." Then the group table, a boxplot, the interval figure,
and caveats (which test led and why, duplicates collapsed, any trimmed group).
