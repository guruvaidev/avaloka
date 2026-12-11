---
name: distribution-shape
version: '1.0'
status: ready
description: Describe how a measure is distributed and decide, by code, whether its summary should be mean and standard
  deviation or median and interquartile range.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 51
- 19
roles:
  required:
  - role: measure
    hints:
    - amount
    - charge
    - duration
    - revenue
    - latency
    - score
  optional:
  - role: dimension
    hints:
    - segment
    - region
    - condition
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: describe
  uses: recipe:describe
  lane: online
  after:
  - profile
- id: quantiles
  uses: sql:quantiles
  params:
    quantiles:
    - 0.01
    - 0.05
    - 0.25
    - 0.5
    - 0.75
    - 0.95
    - 0.99
  lane: online
  query: "SELECT quantile_cont({measure}, [0.01, 0.05, 0.25, 0.5, 0.75, 0.95, 0.99]) AS quantiles,\n       count({measure})\
    \ AS n, min({measure}) AS min, max({measure}) AS max,\n       count(*) FILTER (WHERE {measure} <= 0) AS non_positive\n\
    FROM t\n"
  after:
  - describe
- id: skew
  uses: primitive:scipy.stats.skew
  params:
    bias: false
  lane: online
  after:
  - quantiles
- id: kurtosis
  uses: primitive:scipy.stats.kurtosis
  params:
    fisher: true
  lane: online
  after:
  - skew
- id: shapiro
  uses: primitive:scipy.stats.shapiro
  params:
    max_n: 5000
  lane: online
  after:
  - kurtosis
- id: normaltest
  uses: primitive:scipy.stats.normaltest
  lane: online
  after:
  - shapiro
checks:
- id: min_rows
  guard: At least 30 non-null values per measure, else only counts and quantiles are reported and no shape is asserted.
- id: normality_at_scale
  guard: Shapiro-Wilk runs on at most 5,000 values; above that the p-value is not reported because any real data
    rejects normality at that size. Skewed means absolute sample skewness above 1 or a lognormal fit with higher
    log-likelihood than a normal fit; a p-value alone never decides the label. A skewed measure is summarised by
    median and IQR with the mean shown second; a symmetric one by mean and standard deviation with the median second.
    The 1st, 5th, 95th and 99th percentiles are always listed so a reader can see the tail the summary hides. The
    share of zeros and of negative values is reported before any log transform is proposed; a log fit is skipped
    when either is non-zero.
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
  generator: avaloka.skills.datasets.distribution_shape:dataset
  seed: 20261129
  planted_truth:
  - id: skewed_column
    kind: label
    description: planted skewed_column = "claim_amount"
  - id: symmetric_column
    kind: label
    description: planted symmetric_column = "visit_minutes"
  - id: summary
    kind: value
    description: 'planted summary = {"claim_amount": "median_iqr", "visit_minutes": "mean_sd"}'
  public:
  - name: UCI Diabetes 130-US Hospitals
    url: https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008
    spdx: CC-BY-4.0
    attribution: Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999-2008.
      UCI Machine Learning Repository. doi:10.24432/C5230J
questions:
- What is a typical claim amount, and how long is the tail?
- Is visit duration normally distributed enough to report an average?
- Should we quote the median or the mean order value in the board pack?
references:
- descriptive statistics
- distributions
- robust statistics
---
## Use when

The question is about one measure's spread or typical value: "What does a typical
claim look like?", "Is billing per condition tightly clustered or long-tailed?",
or the first step before any group comparison. Not for comparing groups (use
`two_sample_comparison` or `anova_group_differences`), not for finding individual
outliers (use `univariate_outliers`).

## Clarify first

- Which column is the measure when several numeric columns fit the words.
- Whether zero rows are real values (no charge) or missing values coded as zero.
- Whether the summary is for the whole table or per segment.

## Method

1. `recipe:profile` and `recipe:describe` for counts, nulls and the five-number summary.
2. Quantiles at 1, 5, 25, 50, 75, 95 and 99 percent in SQL.
3. Sample skewness (bias-corrected) and excess kurtosis.
4. Shapiro-Wilk on at most 5,000 values; D'Agostino's normaltest for the record.
5. Normal and lognormal maximum-likelihood fits when every value is positive; the
   one with the higher log-likelihood is named.
6. The summary statistic is chosen from the shape, by code (see guards).

## Statistical guards

See `checks`: thirty values minimum; Shapiro only at small n; shape is decided by
skewness and fit, not by a p-value; the summary follows the shape; tails are
always shown; zeros and negatives are counted before any log transform.

## Report

Headline: "<measure> is <skewed right|roughly symmetric>: median <m>, IQR <q1>–<q3>
(mean <mean>)" or the mean/sd form. Then the per-measure summary table, a histogram
with the median and mean marked, the skewness figure, and caveats (sample size,
the normality test that was or was not run, zeros).
