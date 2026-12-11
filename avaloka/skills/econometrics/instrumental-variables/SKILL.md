---
name: instrumental-variables
version: '1.0'
status: ready
description: Estimate the effect of a driver that is itself chosen in response to the outcome, using an instrument
  that moves the driver and nothing else, with the weak-instrument test and the untestable assumption stated.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 42
roles:
  required:
  - role: outcome
    hints:
    - units
    - quantity
    - signups
    - sales
  - role: measure
    hints:
    - price
    - spend
    - hours
    - dose
  - role: key
    hints:
    - input_cost_index
    - cost_shifter
    - distance
    - lottery
    - rainfall
  optional:
  - role: dimension
    hints:
    - market
    - region
    - product
  - role: timestamp
    hints:
    - week
    - month
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: naive_ols
  uses: primitive:statsmodels.OLS
  lane: online
  after:
  - profile
- id: first_stage
  uses: primitive:statsmodels.OLS
  params:
    spec: driver ~ instrument (+ controls)
  lane: online
  after:
  - naive_ols
- id: two_stage
  uses: primitive:statsmodels.IV2SLS
  lane: online
  after:
  - first_stage
checks:
- id: weak_instrument_f
  guard: The first-stage F statistic on the instrument is at least 10; below that the instrument is weak and no
    effect is reported, only the F. The report states that the instrument is assumed to affect the outcome only
    through the driver, names this as untestable, and asks the user to confirm it in words. Exactly one endogenous
    driver and at least one instrument; more endogenous drivers than instruments is a refusal.
- id: robustness_cross_check
  guard: The naive OLS estimate is shown next to the IV estimate; an OLS value outside the IV interval is reported
    as evidence of the feared bias.
- id: rows_listed_not_deleted
  guard: When the elasticity form is used, every price and quantity must be positive; non-positive rows are dropped
    and counted.
- id: causal_wording
  guard: '"Effect" may be used only when the first stage is strong and the user has confirmed the exclusion restriction;
    otherwise the IV figure is "the instrumented association".'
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
  generator: avaloka.skills.datasets.instrumental_variables:dataset
  seed: 20261129
  planted_truth:
  - id: elasticity
    kind: value
    description: planted elasticity = -1.2
  - id: ols_biased
    kind: label
    description: planted ols_biased = true
  - id: strong_instrument
    kind: label
    description: planted strong_instrument = true
questions:
- What is the price elasticity of units when input costs are the instrument for price?
- How much do ad impressions move signups, instrumented by the auction price shock?
- Does delivery time affect repeat orders, using distance to the depot as the instrument?
references:
- instrumental variables
- 2SLS
- demand estimation
---
## Use when

The driver is set with the outcome in mind (prices rise when demand is high; ad
spend rises when sales are expected), so a plain regression confounds the two, and
there is a variable that moves the driver for reasons unrelated to the outcome:
"What does price do to units sold, using input costs as the instrument?". Not when
assignment was random (`ab_test_readout`), not when no such instrument exists
(`price_elasticity` with the associational wording).

## Clarify first

- The instrument, and why it should not affect the outcome except through the driver.
- Controls that belong in both stages (season, market).
- Whether the elasticity (log-log) form or the level form is wanted.

## Method

1. `recipe:profile`; naive OLS of outcome on driver for the comparison.
2. First stage: driver on instrument (and controls); F statistic on the instrument.
3. Two-stage least squares; the driver's coefficient and interval.
4. OLS and IV side by side; the gap is the bias the instrument removes.

## Statistical guards

See `checks`: first-stage F ≥ 10; exclusion restriction stated as untestable and
confirmed; one endogenous driver; OLS beside IV; positivity for logs; wording tier.

## Report

Headline: "Instrumenting <driver> with <instrument> (first-stage F = <F>), a 1% rise
in <driver> goes with <elasticity>% in <outcome> (<interval>); naive OLS gave <ols>."
Table, first-stage figure, instrument-versus-driver chart, and the exclusion statement.
