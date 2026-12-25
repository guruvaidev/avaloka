---
name: saas-metrics
version: '1.0'
status: ready
description: Compute MRR and its new/expansion/contraction/churn bridge, logo churn, CAC and payback from subscription
  and spend rows, refusing to report when the bridge does not reconcile to the MRR change.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 60
- 9
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - account_id
    - subscription_id
  - role: timestamp
    hints:
    - month
    - period
    - billing_month
  - role: measure
    hints:
    - amount_billed
    - amount
    - mrr
    - recurring_amount
    - marketing_spend
    - sales_spend
    - acquisition_spend
    many: true
  optional:
  - role: dimension
    hints:
    - billing_period
    - plan_interval
    - plan
    - is_trial
    - trial
    many: true
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: normalise
  uses: sql:normalise
  params:
    rule: annual amounts / 12, quarterly / 3; trials excluded
  lane: online
  query: |
    SELECT {unit_id} AS customer_id, date_trunc('month', {timestamp}) AS month, {dimension} AS plan,
           {measure} / CASE billing_period WHEN 'annual' THEN 12 WHEN 'quarterly' THEN 3 ELSE 1 END AS mrr
    FROM t
    WHERE NOT is_trial
  after:
  - profile
- id: mrr
  uses: sql:mrr
  params:
    aggregate: sum
    by: month
  lane: online
  query: |
    SELECT month, sum(mrr) AS mrr, count(DISTINCT customer_id) AS logos
    FROM normalise
    GROUP BY 1
    ORDER BY 1
  after:
  - normalise
- id: bridge
  uses: sql:bridge
  params:
    components:
    - new
    - expansion
    - contraction
    - churned
    key: customer_month_lag
  lane: online
  query: |
    WITH cm AS (
      SELECT customer_id, month, sum(mrr) AS mrr FROM normalise GROUP BY 1, 2
    ),
    lagged AS (
      SELECT COALESCE(c.customer_id, p.customer_id) AS customer_id,
             COALESCE(c.month, p.month + INTERVAL 1 MONTH) AS month,
             COALESCE(c.mrr, 0) AS mrr, COALESCE(p.mrr, 0) AS prev_mrr
      FROM cm c FULL OUTER JOIN cm p
        ON c.customer_id = p.customer_id AND c.month = p.month + INTERVAL 1 MONTH
    )
    SELECT month,
           sum(mrr) FILTER (WHERE prev_mrr = 0 AND mrr > 0) AS new,
           sum(mrr - prev_mrr) FILTER (WHERE prev_mrr > 0 AND mrr > prev_mrr) AS expansion,
           sum(prev_mrr - mrr) FILTER (WHERE mrr > 0 AND mrr < prev_mrr) AS contraction,
           sum(prev_mrr) FILTER (WHERE prev_mrr > 0 AND mrr = 0) AS churned,
           count(*) FILTER (WHERE prev_mrr > 0) AS opening_logos,
           count(*) FILTER (WHERE prev_mrr > 0 AND mrr = 0) AS churned_logos
    FROM lagged
    WHERE month <= (SELECT max(month) FROM normalise)   -- the month after the last one is not a churn event
    GROUP BY 1
    ORDER BY 1
  after:
  - mrr
- id: reconcile
  uses: sql:reconcile
  params:
    rule: new + expansion - contraction - churned equals MRR change, every month
  lane: online
  query: |
    SELECT b.month, m.mrr, lag(m.mrr) OVER (ORDER BY b.month) AS prev_mrr,
           m.mrr - lag(m.mrr) OVER (ORDER BY b.month)
             - (COALESCE(b.new, 0) + COALESCE(b.expansion, 0) - COALESCE(b.contraction, 0) - COALESCE(b.churned, 0)) AS residual
    FROM bridge b JOIN mrr m USING (month)
    ORDER BY b.month
  after:
  - bridge
- id: churn_trend
  uses: recipe:trend
  params:
    measure: logo_churn_rate
    grain: month
  lane: online
  after:
  - reconcile
- id: churn_spike
  uses: primitive:scipy.stats.binomtest
  params:
    null: median_monthly_churn_rate
    alternative: greater
    alpha: 0.001
  lane: online
  after:
  - churn_trend
- id: cac
  uses: sql:cac
  params:
    formula: spend in month / new logos in month
    window: same_month
  lane: online
  query: |
    -- marketing_spend is the acquisition spend per month (measure, many); amount_billed binds {measure}
    WITH cm AS (SELECT customer_id, month, sum(mrr) AS mrr FROM normalise GROUP BY 1, 2),
    lagged AS (
      SELECT COALESCE(c.month, p.month + INTERVAL 1 MONTH) AS month, COALESCE(c.mrr, 0) AS mrr, COALESCE(p.mrr, 0) AS prev_mrr
      FROM cm c FULL OUTER JOIN cm p ON c.customer_id = p.customer_id AND c.month = p.month + INTERVAL 1 MONTH
    ),
    new_logos AS (
      SELECT month, count(*) FILTER (WHERE prev_mrr = 0 AND mrr > 0) AS new_logos, sum(mrr) FILTER (WHERE prev_mrr = 0 AND mrr > 0) AS new_mrr
      FROM lagged WHERE month <= (SELECT max(month) FROM normalise) GROUP BY 1
    )
    SELECT n.month,
           s.spend / NULLIF(n.new_logos, 0) AS cac,
           s.spend / NULLIF(n.new_logos, 0) / NULLIF(n.new_mrr / NULLIF(n.new_logos, 0), 0) AS payback_months
    FROM new_logos n
    JOIN (SELECT date_trunc('month', {timestamp}) AS month, max(marketing_spend) AS spend FROM t GROUP BY 1) s USING (month)
    ORDER BY n.month
  after:
  - churn_spike
checks:
- id: control_total_tie_out
  guard: For every month, new plus expansion minus contraction minus churned must equal the change in MRR to the
    cent; otherwise the metrics are withheld and the first unreconciled month is shown.
- id: unit_consistency
  guard: An annual or quarterly billed amount is divided by its months before it enters MRR; the billing interval
    column is required when amounts are not already monthly.
- id: rows_listed_not_deleted
  guard: Rows flagged as trial contribute nothing to MRR or logo counts; their count is reported.
- id: declared_before_running
  guard: A customer is churned in month t when present with MRR above zero in t-1 and absent or at zero in t; a
    pause is churn until it returns, which then counts as new, and this is stated. CAC divides the window's acquisition
    spend by the window's new logos; the window (same month or lagged) is stated and a month with zero new logos
    reports no CAC.
- id: min_group_n
  guard: A churn spike is a month whose churned-logo count is improbable (one-sided binomial p < 0.001) under the
    median monthly churn rate for that month's opening base, assessed only when the opening base is at least 50;
    a rate threshold alone is never used because small bases swing.
outputs:
- metric
- chart
- table
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.saas_metrics:dataset
  seed: 20261129
  planted_truth:
  - id: churn_spike_month
    kind: value
    description: planted churn_spike_month = 18
  - id: cac
    kind: value
    description: planted cac = 500.0
  - id: bridge_max_residual
    kind: value
    description: planted bridge_max_residual = 0.0
questions:
- What is our MRR bridge for the last twelve months?
- Which month had the churn spike, and how big was the base?
- What is CAC and payback this quarter?
references:
- SaaS metrics
- MRR
- CAC
- cohort analysis
---
## Use when

A founder or finance lead wants the subscription numbers that go into an investor
update, each one checked: "What is MRR and how did it move?", "What is our CAC and
payback?". Not for predicting who will churn (the `churn` deep skill), not for revenue
recognition rules (use `revenue_recognition_checks`).

## Clarify first

- The billing interval column, when amounts are not already monthly.
- How trials are marked.
- Which spend counts as acquisition spend, and the CAC window.

## Method

1. `recipe:profile`; normalise amounts to monthly; drop trials.
2. MRR per month; per customer, compare month t with t-1 to classify new, expansion,
   contraction and churned MRR; logo counts the same way.
3. Reconcile the bridge to the MRR change every month; stop if it does not hold.
4. `recipe:trend` on the logo churn rate; a month is a spike when its churned-logo
   count is improbable under the median rate for its opening base (binomial, p < 0.001).
5. CAC = acquisition spend over new logos in the stated window; payback = CAC over
   average new-logo MRR.

## Statistical guards

The bridge identity is a hard gate; everything else is definitional: normalisation,
trials, the churn definition, the CAC window, and the minimum base for calling a spike.

## Report

Headline: "MRR is <value>, up <change> in <month> (new <n>, expansion <e>, contraction
<c>, churn <ch>); logo churn <rate>, CAC <cac>, payback <months> months." The waterfall,
the monthly table, the reconciliation table, the churn line, and caveats.
