---
name: tenure-cohorts
version: '1.0'
status: ready
description: Follow hiring cohorts through 6, 12 and 24 months of tenure with censoring respected, and reconcile
  the headcount roll-forward so the cohort that loses people early is named with the numbers behind it.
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
  - role: timestamp
    hints:
    - hire_date
    - start_date
    - joined
    - exit_date
    - termination_date
    - left_on
    many: true
  - role: unit_id
    hints:
    - employee_id
    - worker_id
  optional:
  - role: dimension
    hints:
    - team
    - department
    - location
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: cohorts
  uses: recipe:cohort_retention
  params:
    grain: quarter
    horizons_months:
    - 6
    - 12
    - 24
  lane: online
  after:
  - profile
- id: censoring
  uses: sql:censoring
  params:
    snapshot: max_observed_date
    censor_if_horizon_unreached: true
  lane: online
  query: |
    -- hire_date and exit_date are the columns bound to {timestamp} (many)
    WITH snapshot AS (SELECT greatest(max(hire_date), max(exit_date)) AS as_of FROM t)
    SELECT date_trunc('quarter', hire_date) AS cohort, h.months AS horizon_months,
           count(*) AS hired,
           bool_and(s.as_of >= hire_date + to_months(h.months)) AS observed_to_horizon,
           count(*) FILTER (WHERE exit_date IS NULL OR exit_date > hire_date + to_months(h.months)) AS survived
    FROM t, snapshot s, (SELECT unnest([6, 12, 24]) AS months) h
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - cohorts
- id: roll_forward
  uses: sql:roll_forward
  params:
    identity: start + hires - exits = end
    by: quarter
  lane: online
  query: |
    WITH q AS (
      SELECT DISTINCT date_trunc('quarter', hire_date) AS quarter FROM t
      UNION SELECT DISTINCT date_trunc('quarter', exit_date) FROM t WHERE exit_date IS NOT NULL
    )
    SELECT q.quarter,
           count(*) FILTER (WHERE t.hire_date < q.quarter AND (t.exit_date IS NULL OR t.exit_date >= q.quarter)) AS opening,
           count(*) FILTER (WHERE date_trunc('quarter', t.hire_date) = q.quarter) AS hires,
           count(*) FILTER (WHERE date_trunc('quarter', t.exit_date) = q.quarter) AS exits,
           count(*) FILTER (WHERE t.hire_date < q.quarter + INTERVAL 3 MONTH
                             AND (t.exit_date IS NULL OR t.exit_date >= q.quarter + INTERVAL 3 MONTH)) AS closing,
           opening + hires - exits - closing AS residual
    FROM q CROSS JOIN t
    GROUP BY 1
    ORDER BY 1
  after:
  - censoring
- id: gap
  uses: primitive:statsmodels.stats.proportion.proportion_confint
  params:
    method: wilson
  lane: online
  after:
  - roll_forward
checks:
- id: small_cell_suppression
  guard: A hiring cohort with fewer than 20 employees is not reported on its own; it is pooled with its neighbour
    or suppressed, and the pooling is stated. Employee ids are used to count and never appear in any output cell.
- id: right_censoring
  guard: Survival at a horizon is computed only for employees whose hire date is at least that many months before
    the snapshot; cohorts that have not reached the horizon are shown as censored, never as 100% retained.
- id: control_total_tie_out
  guard: For every quarter, start headcount + hires − exits must equal the next start; a non-zero residual is reported
    and the cohort figures are qualified until it is explained.
- id: rows_listed_not_deleted
  guard: An exit date before its hire date, or a missing hire date, is excluded and counted; more than 1% such rows
    is a refusal.
- id: wilson_not_wald
  guard: The headline cohort's survival carries a Wilson interval and the gap to the other cohorts is reported only
    when the intervals do not overlap.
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
  generator: avaloka.skills.datasets.tenure_cohorts:dataset
  seed: 20261129
  planted_truth:
  - id: weak_cohort
    kind: label
    description: planted weak_cohort = "2025Q1"
  - id: survival_gap_pp_min
    kind: value
    description: planted survival_gap_pp_min = 12
  - id: roll_forward_residual
    kind: value
    description: planted roll_forward_residual = 0
  - id: censored_cohorts_at_12m
    kind: set
    description: planted censored_cohorts_at_12m = ["2025Q4", "2026Q1", "2026Q2"]
questions:
- Which hiring quarter has the worst first-year retention?
- Does start + hires − exits match our headcount every quarter?
- How many of the 2024 hires are still here at 24 months?
references:
- headcount
- tenure cohorts
- cohort analysis
- retention curves
---
## Use when

A people question is about who stays: "Is the class we hired in Q1 leaving faster
than earlier ones?", "What is our 12-month retention by hiring quarter?", "Does the
headcount report tie out?". Not for the drivers of leaving (use `attrition_drivers`),
not for customer cohorts (use `cohort_ltv_curves`).

## Clarify first

- The snapshot date, if it is not the latest date in the file.
- Whether transfers and rehires count as exits and hires.
- The cohort grain (quarter by default; month if cohorts stay above 20).

## Method

1. `recipe:profile`, then rows with an exit before hire or no hire date are set aside and counted.
2. `recipe:cohort_retention` on hire quarter with 6-, 12- and 24-month horizons.
3. Censoring: a cohort contributes to a horizon only if the snapshot is past it.
4. The quarterly headcount roll-forward in SQL, with the residual per quarter.
5. The lowest 12-month survival with a Wilson interval; the gap to the median of
   the other cohorts is reported when the intervals are disjoint.

## Statistical guards

See `checks`: cohorts under 20 pooled or suppressed; right-censoring; the roll-forward
must reconcile; bad dates excluded and counted; intervals on the headline; no ids.

## Report

Headline: "The <cohort> cohort retained <x>% at 12 months (95% <lo>–<hi>) against
<y>% for the other cohorts; the roll-forward reconciles to 0." The survival table,
a cohort heatmap, the roll-forward table, and caveats (censored cohorts, pooling).
