---
name: correlation-analysis
version: '1.0'
status: ready
description: Measure how two or more measures move together with Pearson and Spearman side by side, the sample sizes
  shown, a shared time factor partialled out, and wording that stays associational.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 42
- 31
roles:
  required:
  - role: measure
    hints:
    - spend
    - signups
    - revenue
    - win_rate
    - visits
    - temperature
  - role: quantity
    hints:
    - signups
    - conversions
    - sales
    - deal_size
    - units
  optional:
  - role: timestamp
    hints:
    - date
    - week
    - month
  - role: dimension
    hints:
    - channel
    - region
    - segment
    - source
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: correlate
  uses: recipe:correlate
  lane: online
  after:
  - profile
- id: pearson
  uses: primitive:scipy.stats.pearsonr
  lane: online
  after:
  - correlate
- id: spearman
  uses: primitive:scipy.stats.spearmanr
  lane: online
  after:
  - pearson
- id: pairs
  uses: primitive:avaloka.stats.correlation_pairs
  params:
    threshold: 0.3
    top: 15
  lane: online
  after:
  - spearman
- id: partial_on_time
  uses: primitive:statsmodels.OLS
  params:
    spec: residualise both measures on month-of-year dummies, then correlate
  lane: online
  after:
  - pairs
checks:
- id: min_rows
  guard: At least 30 complete pairs per correlation; pairs with a null in either measure are dropped and the count
    of pairs used is printed next to every coefficient.
- id: robustness_cross_check
  guard: Spearman's rho is always reported beside Pearson's r; when they differ by more than 0.2 the relation is
    called monotone but not linear and the scatter is shown. The correlation is recomputed without the 1% most extreme
    points on either measure; a change of more than 0.15 is reported as outlier-driven.
- id: effect_size_reported
  guard: Each coefficient carries a 95% interval (Fisher z); a bare p-value is never the headline.
- id: min_group_n
  guard: When a dimension exists and correlations are reported per group, each group's n is printed and groups under
    30 are omitted with a note.
- id: stationarity
  guard: When a time column exists, both measures are residualised on the seasonal period (month or week of year)
    and the partial correlation is reported; a drop of more than half names seasonality as the likely common driver.
- id: causal_wording
  guard: The report says "associated with" or "moves with"; "caused", "drives" and "effect" are forbidden in this
    skill's output.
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
  generator: avaloka.skills.datasets.correlation_analysis:dataset
  seed: 20261129
  planted_truth:
  - id: pearson_spend_signups
    kind: value
    description: planted pearson_spend_signups = 0.6
  - id: pearson_tolerance
    kind: value
    description: planted pearson_tolerance = 0.1
  - id: nonlinear_pair
    kind: set
    description: planted nonlinear_pair = ["spend", "support_tickets"]
  - id: partial_drops_by_half
    kind: label
    description: planted partial_drops_by_half = true
  - id: wording
    kind: label
    description: planted wording = "associated"
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Do marketing spend and signups move together week to week?
- Which opportunity fields are most associated with win rate, with group sizes?
- Is store temperature related to beverage sales?
references:
- correlation
- association vs causation
- confounding
---
## Use when

Two or more numeric columns and the question "do they move together?": "Does paid
spend track signups?", "Which deal attributes go with win rate?". Not for a
treatment and an outcome (use `difference_in_differences` or `ab_test_readout`),
not for predicting one from several (use `ols_diagnostics`), not for a single
numeric against a categorical group (use `two_sample_comparison` or
`anova_group_differences`).

## Clarify first

- Which measures; with many numeric columns, the top pairs by absolute rho are listed.
- Whether the rows are a time series (then the shared-season check runs) or a cross-section.
- Whether to report per group.

## Method

1. `recipe:profile`, then `recipe:correlate` on the named measures.
2. Pearson r and Spearman rho per pair, complete pairs only, with Fisher-z intervals.
3. All-pairs table above the threshold through `correlation_pairs`.
4. With a time column: residualise both measures on period-of-year dummies and
   correlate the residuals (partial correlation given season).
5. Robustness: recompute without the 1% extremes.

## Statistical guards

See `checks`: thirty pairs, both coefficients, intervals, group sizes, the shared-time
check, no causal words, outlier influence.

## Report

Headline: "<A> and <B> are associated: r = <r> (<lo>, <hi>), rho = <rho>, n = <n>;
after removing the seasonal pattern r = <partial>." Scatter, heatmap for many pairs,
and caveats (pairs dropped, groups omitted, outlier influence).
