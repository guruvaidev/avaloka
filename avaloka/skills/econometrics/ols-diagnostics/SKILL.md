---
name: ols-diagnostics
version: '1.0'
status: ready
description: Fit a linear regression a CFO can read, with each coefficient in the measure's units and an interval,
  after the diagnostics that decide whether those intervals can be trusted.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 26
roles:
  required:
  - role: outcome
    hints:
    - revenue
    - margin
    - sales
    - cost
    - units
  - role: measure
    hints:
    - price
    - price_index
    - discount
    - discount_pct
    - spend
    - impressions
  optional:
  - role: dimension
    hints:
    - region
    - segment
    - channel
    - product_line
  - role: unit_id
    hints:
    - store_id
    - account_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: regress
  uses: recipe:regress
  lane: online
  after:
  - profile
- id: vif
  uses: primitive:statsmodels.stats.outliers_influence.variance_inflation_factor
  params:
    limit: 10
  lane: online
  after:
  - regress
- id: fit
  uses: primitive:statsmodels.OLS
  params:
    cov: HC3 when Breusch-Pagan rejects, else nonrobust
  lane: online
  after:
  - vif
- id: heteroscedasticity
  uses: primitive:statsmodels.stats.diagnostic.het_breuschpagan
  lane: online
  after:
  - fit
- id: residual_normality
  uses: primitive:statsmodels.stats.stattools.jarque_bera
  lane: online
  after:
  - heteroscedasticity
- id: autocorrelation
  uses: primitive:statsmodels.stats.stattools.durbin_watson
  lane: online
  after:
  - residual_normality
checks:
- id: min_rows
  guard: At least 10 rows per predictor (dummy columns counted), else the model is refused with the count.
- id: collinearity_reported
  guard: A predictor with VIF above 10 is reported as collinear; of a collinear pair only the first is kept, and
    the drop is disclosed.
- id: clustered_errors
  guard: Breusch-Pagan p below 0.05 switches the covariance to HC3; the p-value and the switch are both reported.
- id: normality_at_scale
  guard: Jarque-Bera p and the Durbin-Watson statistic are reported; DW outside 1.5–2.5 on ordered rows is an autocorrelation
    caveat.
- id: unit_consistency
  guard: Every coefficient is stated in the target's unit per unit of the predictor, with its interval; standardised
    betas are secondary.
- id: causal_wording
  guard: Predictors were observed, not assigned, so a coefficient is "associated with", never an effect; the causal-question
    flag pins this.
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
  generator: avaloka.skills.datasets.ols_diagnostics:dataset
  seed: 20261129
  planted_truth:
  - id: price_index_coef
    kind: value
    description: planted price_index_coef = 12.0
  - id: discount_pct_coef
    kind: value
    description: planted discount_pct_coef = -80.0
  - id: region_b_coef
    kind: value
    description: planted region_b_coef = 50.0
  - id: collinear_pair
    kind: set
    description: planted collinear_pair = ["ad_spend", "ad_impressions"]
  - id: heteroscedastic
    kind: label
    description: planted heteroscedastic = true
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- How much revenue is associated with each point of discount, holding price fixed?
- Which of price, promotion and region explain margin, and by how much?
- Is the spend-to-revenue relationship the same once region is controlled for?
references:
- OLS
- regression diagnostics
- multicollinearity
---
## Use when

The question asks how several numeric drivers relate to one numeric outcome and
wants the size of each relationship in money or units: "What moves revenue: price,
discount or region?". Not for a yes/no outcome (use `logistic_drivers`), not for
repeated units over time (use `panel_fixed_effects`), not for a causal claim about
one intervention (`difference_in_differences`, `instrumental_variables`).

## Clarify first

- Which column is the outcome, when more than one revenue-like column exists.
- Whether rows are ordered in time (the autocorrelation check depends on it).
- Any predictor that is a transformation of another (it will show up as collinear).

## Method

1. `recipe:profile`, then `recipe:regress` for the baseline fit and its gates.
2. VIF on every predictor; a pair above the limit keeps its first member.
3. OLS; Breusch-Pagan on the residuals; refit with HC3 covariance if it rejects.
4. Jarque-Bera on residuals and Durbin-Watson on their order, reported as caveats.
5. Coefficients with 95% intervals in the outcome's unit; R² and n.

## Statistical guards

See `checks`: ten rows per predictor; VIF limit with disclosed drop; robust errors
when the variance is not constant; residual checks shown, not hidden; units stated;
associational wording.

## Report

Headline: "Each point of <predictor> is associated with <coef> <unit> of <outcome>
(<interval>), holding the others fixed; n = <n>, R² = <r2>." Then the coefficient
table, residuals-versus-fitted, the VIF figure, and the caveats.
