---
name: collections-dso-cohorts
version: '1.0'
status: ready
description: Track how long customers take to pay by onboarding cohort across quarters, with open invoices treated
  as censored, so a cohort that is slipping is found before it shows in DSO.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 25
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - account_id
  - role: timestamp
    hints:
    - invoice_date
    - issue_date
    - paid_date
    - payment_date
    - settled_date
    - onboarded_at
    - first_invoice_date
    - signup_date
    - due_date
    many: true
  - role: measure
    hints:
    - amount
    - invoice_amount
    - total
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: cohorts
  uses: sql:cohorts
  params:
    cohort: quarter of onboarding (or first invoice)
    period: quarter of invoice
  lane: online
  query: |
    -- invoice_date, paid_date and onboarded_at are the columns bound to {timestamp} (many)
    SELECT {unit_id} AS customer_id, invoice_date, paid_date, {measure} AS amount,
           date_trunc('quarter', onboarded_at) AS cohort,
           date_trunc('quarter', invoice_date) AS period
    FROM t
  after:
  - profile
- id: days_to_pay
  uses: sql:days_to_pay
  params:
    statistic:
    - median
    - mean
    - paid_in_30_rate
    exclude: unpaid invoices
  lane: online
  query: |
    SELECT cohort, period,
           count(*) AS paid_invoices,
           quantile_cont(date_diff('day', invoice_date, paid_date), 0.5) AS median_days,
           avg(date_diff('day', invoice_date, paid_date)) AS mean_days,
           avg(CASE WHEN date_diff('day', invoice_date, paid_date) <= 30 THEN 1 ELSE 0 END) AS paid_in_30_rate
    FROM cohorts
    WHERE paid_date IS NOT NULL
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - cohorts
- id: retention_shape
  uses: recipe:cohort_retention
  params:
    measure: paid_in_30
  lane: online
  after:
  - days_to_pay
- id: dso
  uses: sql:dso
  params:
    formula: receivables at quarter end / invoiced in quarter * days
  lane: online
  query: |
    WITH q AS (SELECT DISTINCT date_trunc('quarter', invoice_date) AS period FROM t)
    SELECT q.period,
           sum(t.{measure}) FILTER (WHERE t.paid_date IS NULL OR t.paid_date > q.period + INTERVAL 3 MONTH) AS receivables_at_quarter_end,
           sum(t.{measure}) FILTER (WHERE date_trunc('quarter', t.invoice_date) = q.period) AS invoiced_in_quarter,
           sum(t.{measure}) FILTER (WHERE t.paid_date IS NULL OR t.paid_date > q.period + INTERVAL 3 MONTH)
             / NULLIF(sum(t.{measure}) FILTER (WHERE date_trunc('quarter', t.invoice_date) = q.period), 0) * 91 AS dso_days
    FROM q JOIN t ON t.invoice_date < q.period + INTERVAL 3 MONTH
    GROUP BY 1
    ORDER BY 1
  after:
  - retention_shape
- id: drift
  uses: sql:drift
  params:
    per_cohort: latest quarter median minus first quarter median
  lane: online
  query: |
    -- drift is the cohort's latest median minus its own first observed median (cells under 30 paid invoices dropped)
    WITH per AS (SELECT cohort, period, median_days FROM days_to_pay WHERE paid_invoices >= 30)
    SELECT cohort,
           arg_max(median_days, period) - arg_min(median_days, period) AS drift_days,
           min(period) AS first_period, max(period) AS last_period
    FROM per
    GROUP BY 1
    HAVING count(*) >= 2
    ORDER BY drift_days DESC
  after:
  - dso
checks:
- id: right_censoring
  guard: An invoice without a payment date is right-censored; it is excluded from days-to-pay and counted in receivables,
    never given the as-of date as a payment date. The most recent quarter's days-to-pay is biased low because slow
    payers are still open; the open share is printed beside it.
- id: rank_test_when_skewed
  guard: Days to pay is reported as median and mean; a drift is claimed only when both move in the same direction.
- id: min_group_n
  guard: A cohort-quarter with fewer than 30 paid invoices is shown with its count and excluded from the drift comparison.
- id: duplicates
  guard: The unit is the invoice; customer-level averages are computed only when asked, because one large customer
    would otherwise dominate.
- id: declared_before_running
  guard: DSO is computed from receivables at quarter end over the quarter's invoicing, and the formula is stated
    with the day count used.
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
  generator: avaloka.skills.datasets.collections_dso_cohorts:dataset
  seed: 20261129
  planted_truth:
  - id: q1_cohort_drift_days
    kind: value
    description: planted q1_cohort_drift_days = 9.0
  - id: q2_cohort_drift_days
    kind: value
    description: planted q2_cohort_drift_days = 0.0
  - id: open_invoices_excluded
    kind: label
    description: planted open_invoices_excluded = true
questions:
- Are customers we onboarded in Q1 paying later each quarter?
- What is DSO by quarter, and which cohort moved it?
- What share of last quarter's invoices are still open?
references:
- receivables
- DSO
- cohorts
- cohort analysis
---
## Use when

Collections or finance asks whether payment behaviour is slipping and for whom:
"Which customers pay later each quarter?", "Is DSO rising because of new customers
or old ones?". Not for a single DSO figure with no cohort view (plain SQL), not for
credit default modelling (use `credit_scorecard`).

## Clarify first

- The cohort key: onboarding date, first invoice date or contract start.
- The as-of date for open invoices, when it is not today.
- Whether due date or invoice date anchors "days to pay".

## Method

1. `recipe:profile`; assign each invoice a cohort (onboarding quarter) and a period
   (invoice quarter).
2. Days to pay for paid invoices only; median, mean and paid-in-30 rate per cohort-quarter.
3. `recipe:cohort_retention` on paid-in-30 for the heatmap shape.
4. DSO per quarter from receivables at quarter end and the quarter's invoicing.
5. Drift per cohort: latest quarter median minus first quarter median, for cohorts with
   at least 30 paid invoices in both.

## Statistical guards

Censoring is the main one: open invoices are not paid invoices, and the newest quarter
is biased low until they close. Medians lead because invoice payment times are skewed;
small cohort-quarters are shown, not compared; the unit is the invoice.

## Report

Headline: "Customers onboarded in <cohort> pay <d> days later in <Q> than in their first
quarter (median); the <other> cohort is flat." The cohort-by-quarter table, the heatmap,
DSO by quarter with the open share, and caveats.
