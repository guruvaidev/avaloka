---
name: paired-comparison
version: '1.0'
status: ready
description: Compare the same units before and after, or under two conditions, pairing by id so unit-to-unit variation
  cancels, with the test chosen from the shape of the differences.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 37
- 62
roles:
  required:
  - role: measure
    hints:
    - sales
    - orders
    - score
    - wait_minutes
    - cost
  - role: unit_id
    hints:
    - store_id
    - customer_id
    - patient_id
    - machine_id
  - role: stage
    hints:
    - period
    - phase
    - condition
    - before_after
  optional:
  - role: timestamp
    hints:
    - date
    - month
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: pair
  uses: sql:pair
  params:
    pivot: id × stage
    keep: complete_pairs
  lane: online
  query: "SELECT {unit_id},\n       max({measure}) FILTER (WHERE {stage} = 'before') AS before,\n       max({measure})\
    \ FILTER (WHERE {stage} = 'after') AS after\nFROM t GROUP BY 1\nHAVING count(DISTINCT {stage}) = 2\n"
  after:
  - profile
- id: shape
  uses: primitive:scipy.stats.shapiro
  params:
    true: differences
    max_n: 5000
  lane: online
  after:
  - pair
- id: paired_t
  uses: primitive:scipy.stats.ttest_rel
  lane: online
  after:
  - shape
- id: signed_rank
  uses: primitive:scipy.stats.wilcoxon
  params:
    zero_method: wilcox
  lane: online
  after:
  - paired_t
- id: interval
  uses: primitive:scipy.stats.bootstrap
  params:
    statistic: median_difference
    n_resamples: 2000
  lane: online
  after:
  - signed_rank
checks:
- id: exactly_two_groups
  guard: The stage column has exactly two values; each id contributes one value per stage (several are averaged
    and the averaging is disclosed).
- id: missing_share
  guard: Ids missing either stage are dropped and counted; the dropped share is in the report and above 20% is a
    data_quality caveat.
- id: min_rows
  guard: At least 20 complete pairs, else the pairs are listed and no test runs.
- id: normality_at_scale
  guard: Shapiro-Wilk and skewness are computed on the paired differences, not on the raw values; absolute skewness
    above 1 or Shapiro p under 0.01 makes Wilcoxon the headline.
- id: effect_size_reported
  guard: The median paired difference with a bootstrap interval and Cohen's dz accompany the p-value.
- id: causal_wording
  guard: Without an untreated comparison group the report says "changed", never "caused"; a question about cause
    points to difference_in_differences.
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
  generator: avaloka.skills.datasets.paired_comparison:dataset
  seed: 20261129
  planted_truth:
  - id: median_difference
    kind: value
    description: planted median_difference = 2.5
  - id: direction
    kind: label
    description: planted direction = "after > before"
  - id: headline_test
    kind: label
    description: planted headline_test = "wilcoxon"
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Did sales per store change after the March refit?
- Is the new rota's wait time lower, clinic by clinic?
- Did the same customers order more after the loyalty launch?
references:
- paired t-test
- Wilcoxon signed-rank
- distributions
---
## Use when

The same units are measured twice and the question is whether they moved: "Did
store sales change after the refit, store by store?", "Is wait time lower on the
new rota for the same clinics?". Different units in two groups:
`two_sample_comparison`. A treated and an untreated group over time:
`difference_in_differences`.

## Clarify first

- The id that pairs the rows and the column that names the two stages.
- What to do with ids observed in only one stage.
- Whether several rows per id and stage should be summed or averaged.

## Method

1. `recipe:profile`; pivot to one row per id with a before and an after value.
2. Differences per id; their skewness and Shapiro-Wilk (n ≤ 5,000).
3. Paired t-test and Wilcoxon signed-rank on the differences; the shape decides
   which leads.
4. Median difference with a 2,000-resample bootstrap interval; Cohen's dz.

## Statistical guards

See `checks`: two stages; complete pairs only with the dropped share disclosed;
twenty pairs; the shape check is on the differences; effect size beside p; no
causal wording without a control group.

## Report

Headline: "<measure> <rose|fell> by a median <d> per <unit> (<interval>) between
<stage A> and <stage B>; <test>, p = <p>, n = <pairs> pairs." Then the paired
summary, a chart of the differences, and caveats (dropped ids, which test led).
