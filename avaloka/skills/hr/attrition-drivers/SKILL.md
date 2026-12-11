---
name: attrition-drivers
version: '1.0'
status: ready
description: Find which tenure bands, teams and events go with employee attrition, as odds ratios with intervals,
  with every small cell suppressed so no individual can be read off the report.
domain: hr
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 97
roles:
  required:
  - role: outcome
    hints:
    - attrited
    - left
    - terminated
    - exited
    - is_leaver
  - role: measure
    hints:
    - tenure_months
    - tenure_years
    - pay_ratio
    - compa_ratio
  - role: dimension
    hints:
    - team
    - department
    - tenure_band
    - manager_changed
    - location
  optional:
  - role: unit_id
    hints:
    - employee_id
    - worker_id
  - role: timestamp
    hints:
    - hire_date
    - exit_date
    - snapshot_date
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: pii
  uses: primitive:app.pii.scan_dataframe
  lane: online
  after:
  - profile
- id: rate_table
  uses: sql:rate_table
  params:
    rate_of: target
    by:
    - tenure_band
    - team
    suppress_below: 5
  lane: online
  query: |
    -- tenure_band and team are the columns bound to {dimension} (many); no identifier is selected
    SELECT tenure_band, team,
           CASE WHEN count(*) >= 5 THEN count(*) END AS headcount,
           CASE WHEN count(*) >= 5 THEN sum(CAST({outcome} AS INTEGER)) END AS leavers,
           CASE WHEN count(*) >= 5 THEN sum(CAST({outcome} AS INTEGER)) * 1.0 / count(*) END AS attrition_rate
    FROM t
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - pii
- id: events_per_predictor
  uses: sql:events_per_predictor
  params:
    min_events_per_predictor: 10
  lane: online
  query: |
    SELECT sum(CAST({outcome} AS INTEGER)) AS leavers,
           sum(CAST({outcome} AS INTEGER)) FILTER (WHERE tenure_band = '<1y') AS leavers_short_tenure,
           sum(CAST({outcome} AS INTEGER)) FILTER (WHERE CAST(manager_changed AS BOOLEAN)) AS leavers_manager_changed,
           sum(CAST({outcome} AS INTEGER)) / 3.0 >= 10 AS enough_events_per_term
    FROM t
  after:
  - rate_table
- id: logit
  uses: primitive:statsmodels.Logit
  params:
    predictors:
    - tenure_band
    - manager_changed
    - pay_ratio
    cov: HC1
  lane: online
  after:
  - events_per_predictor
- id: odds_ratios
  uses: primitive:scipy.stats.norm
  params:
    exp_coefficients: true
    alpha: 0.05
  lane: online
  after:
  - logit
checks:
- id: small_cell_suppression
  guard: Any cell of the rate table with fewer than 5 employees is suppressed, no row or column totals are published
    beside it, and if totals are asked for a second cell in that row is suppressed so the blank cannot be recovered
    by subtraction. No row-level record, employee id, name or free text leaves the step; the report carries cells,
    coefficients and counts only.
- id: min_rows
  guard: The logistic model is fitted only when there are at least 10 leavers per predictor term; otherwise predictors
    are dropped in a stated order until that holds, or the step refuses.
- id: protected_attributes_excluded
  guard: Age, sex, ethnicity, disability and similar protected attributes are never used as driver predictors here;
    an equity question goes to the pay_equity skill with its own guards.
- id: min_group_n
  guard: A predictor that perfectly separates leavers from stayers is removed and reported, since its odds ratio
    is unbounded.
- id: effect_size_reported
  guard: Every odds ratio carries its 95% interval and the count of leavers behind it; a point estimate is never
    reported alone.
- id: causal_wording
  guard: Employees were not assigned to teams or tenure bands, so the report says "associated with leaving", never
    "caused".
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
  generator: avaloka.skills.datasets.attrition_drivers:dataset
  seed: 20261129
  planted_truth:
  - id: short_tenure_log_odds
    kind: value
    description: planted short_tenure_log_odds = 0.9
  - id: manager_change_log_odds
    kind: value
    description: planted manager_change_log_odds = 0.7
  - id: suppressed_cells
    kind: value
    description: planted suppressed_cells = 3
  public:
  - name: UCI Adult
    url: https://archive.ics.uci.edu/dataset/2/adult
    spdx: CC-BY-4.0
    attribution: Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20
questions:
- Where are we losing people in their first year?
- Is a manager change associated with employees leaving within six months?
- Which teams have attrition above the company rate, with small teams protected?
references:
- attrition
- logistic drivers
- privacy
- logistic regression
- odds ratios
---
## Use when

An HR or people-analytics question asks why employees leave: "Which teams lose
people in their first year?", "Does a manager change go with leaving?". The unit is
the employee and the outcome is a yes/no exit over a stated window. Not for customer
churn (that is the deep `churn` skill), not for pay gaps between groups (use
`pay_equity`), not for headcount or survival curves by hiring cohort (use `tenure_cohorts`).

## Clarify first

- The attrition window and whether involuntary exits count.
- Which column marks the exit, and whether tenure is at exit or at snapshot.
- Whether the data has already been de-identified; if names or emails are present
  the PII step pseudonymises them before anything is computed.

## Method

1. `recipe:profile`, then a PII scan; identifiers are pseudonymised and never output.
2. An attrition-rate table by tenure band × team in SQL, with cells under the
   suppression threshold blanked and no marginal totals printed beside them.
3. Count leavers per candidate predictor term; drop terms until ≥ 10 leavers per term.
4. Logistic regression of exit on tenure band, manager change and pay ratio with
   robust standard errors; separation is checked before fitting.
5. Odds ratios with 95% intervals, ranked by distance from 1, each with its leaver count.

## Statistical guards

The `checks` list is the contract: k = 5 suppression without recoverable totals;
ten events per predictor; protected attributes never as drivers; no row-level
output; separation detected; intervals beside every ratio; associational wording.

## Report

Headline: "Leaving is <ratio>× as likely (95% <lo>–<hi>) for <band> than for the
reference, and <ratio>× after a manager change; <n> cells suppressed." Then the
suppressed rate table, the odds-ratio table, a bar chart of ratios, and caveats
(suppressions, dropped predictors, wording tier).
