---
name: logistic-drivers
version: '1.0'
status: ready
description: Explain a yes/no outcome such as won, churned or converted by its drivers as odds ratios with intervals,
  with the sample and separation checks that keep the odds honest.
domain: econometrics
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 31
- 32
- 97
roles:
  required:
  - role: outcome
    hints:
    - won
    - converted
    - churned
    - left
    - defaulted
    - approved
  - role: measure
    hints:
    - deal_size
    - tenure
    - amount
    - visits
    - discount
  optional:
  - role: dimension
    hints:
    - source
    - channel
    - region
    - team
    - plan
  - role: unit_id
    hints:
    - opportunity_id
    - customer_id
    - employee_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: rates_by_group
  uses: sql:rates_by_group
  params:
    aggregates:
    - count
    - mean
  lane: online
  query: |
    SELECT {dimension}, count(*) AS n, avg(CAST({outcome} AS DOUBLE)) AS event_rate
    FROM t GROUP BY 1 ORDER BY n DESC
  after:
  - profile
- id: fit
  uses: primitive:statsmodels.Logit
  lane: online
  after:
  - rates_by_group
- id: discrimination
  uses: primitive:sklearn.metrics.roc_auc_score
  lane: online
  after:
  - fit
- id: calibration
  uses: primitive:pandas.qcut
  params:
    bins: 10
  lane: online
  after:
  - discrimination
checks:
- id: min_rows
  guard: The rarer outcome class has at least 10 rows per predictor, else the model is refused and the per-group
    rates are reported instead.
- id: min_group_n
  guard: A categorical predictor whose level has all-events or all-non-events is quasi-complete separation; the
    level is merged or the predictor dropped, and this is disclosed. Every categorical driver's levels are shown
    with their counts; a level under 30 rows is a small_n caveat.
- id: calibration
  guard: Results are odds ratios with 95% intervals; a log-odds coefficient never appears in the headline. Predicted
    versus observed rate by decile is reported with its largest gap; AUC alone is never the quality figure.
- id: causal_wording
  guard: Drivers were observed, so the report says "associated with higher odds", never "causes".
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
  generator: avaloka.skills.datasets.logistic_drivers:dataset
  seed: 20261129
  planted_truth:
  - id: odds_ratio_referral
    kind: value
    description: planted odds_ratio_referral = 2.2255
  - id: odds_ratio_discount
    kind: value
    description: planted odds_ratio_discount = 0.6065
  - id: odds_ratio_deal_size_k
    kind: value
    description: planted odds_ratio_deal_size_k = 1.0202
  - id: separation
    kind: label
    description: planted separation = false
  - id: events_per_predictor_ok
    kind: label
    description: planted events_per_predictor_ok = true
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- What is the win rate by deal source, and which sources matter once size is held fixed?
- Which account traits go with conversion in the trial cohort?
- Does a discount change the odds of closing, controlling for deal size?
references:
- logistic regression
- odds ratios
---
## Use when

The outcome is one of two things and the question is which inputs go with it and
how strongly: "What predicts a won deal?", "Which tenure bands leave most?". Not
for scoring new rows at the best accuracy (use `classification_with_baseline`), not
for a numeric outcome (`ols_diagnostics`), not for people data without the
suppression rule (`attrition_drivers`).

## Clarify first

- Which column is the outcome and which value is the event.
- Whether any column is recorded after the outcome (it would leak; see `leakage_audit`).
- Which categorical columns are drivers and which are identifiers.

## Method

1. `recipe:profile`; event rate per level of each categorical driver in SQL, with counts.
2. Events-per-predictor and separation checks, by code.
3. Logit fit; odds ratios and 95% intervals from the exponentiated coefficients.
4. AUC for discrimination; decile calibration table for honesty of the probabilities.

## Statistical guards

See `checks`: enough events; no separation; odds ratios, not coefficients;
calibration beside AUC; counts for every level; associational wording.

## Report

Headline: "<driver> is associated with <odds ratio>× the odds of <event>
(<interval>); n = <n>, events = <k>, AUC = <auc>." Odds-ratio table, rates by
group with counts, calibration deciles, caveats.
