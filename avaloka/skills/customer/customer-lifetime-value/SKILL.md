---
name: customer-lifetime-value
version: '1.0'
status: ready
description: Measure the margin an acquisition cohort has returned per customer by age, report a fixed-horizon LTV
  only for cohorts old enough to have one, and flag the rest as censored.
domain: customer
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 38
- 60
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - account_id
    - subscriber_id
  - role: timestamp
    hints:
    - invoice_month
    - order_date
    - billing_date
  - role: measure
    hints:
    - revenue
    - amount
    - mrr
    - net_revenue
  optional:
  - role: dimension
    hints:
    - channel
    - plan
    - region
  - role: weight
    hints:
    - margin_rate
    - gross_margin
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: cohort_age
  uses: sql:cohort_age
  params:
    cohort: first_month_of_id
    age: months_since_cohort
  lane: online
  query: |
    WITH cohort AS (
      SELECT {unit_id}, date_trunc('month', min({timestamp})) AS cohort FROM t GROUP BY 1)
    SELECT t.{unit_id}, c.cohort,
           datediff('month', c.cohort, date_trunc('month', t.{timestamp})) AS age,
           sum(t.{measure}) AS amount
    FROM t JOIN cohort c USING ({unit_id})
    GROUP BY 1, 2, 3
  after:
  - profile
- id: cumulative_margin
  uses: sql:cumulative_margin
  params:
    margin_rate: asked_or_1.0
    per: acquired_customer
  lane: online
  query: |
    WITH cohort AS (
      SELECT {unit_id}, date_trunc('month', min({timestamp})) AS cohort FROM t GROUP BY 1),
    by_age AS (
      SELECT c.cohort, datediff('month', c.cohort, date_trunc('month', t.{timestamp})) AS age,
             sum(t.{measure}) * $margin_rate AS margin
      FROM t JOIN cohort c USING ({unit_id}) GROUP BY 1, 2),
    size AS (SELECT cohort, count(*) AS acquired FROM cohort GROUP BY 1)
    SELECT b.cohort, b.age, s.acquired,
           sum(b.margin) OVER (PARTITION BY b.cohort ORDER BY b.age) / s.acquired AS cumulative_margin_per_customer
    FROM by_age b JOIN size s USING (cohort)
    ORDER BY 1, 2
  after:
  - cohort_age
- id: cohort_compare
  uses: recipe:compare_periods
  params:
    dimension: cohort
    measure: ltv_12m
  lane: online
  after:
  - cumulative_margin
checks:
- id: right_censoring
  guard: A cohort without the full horizon of observed months gets margin-to-date and its max age, never a horizon
    LTV, and is labelled censored.
- id: unit_consistency
  guard: LTV is margin; when no margin rate is given the report says the figure is revenue and uses the word revenue,
    not value.
- id: exposure_offset
  guard: Cumulative margin is divided by the cohort's acquired count, so churned customers lower the average instead
    of leaving it.
- id: min_group_n
  guard: Cohorts under 30 customers are shown but excluded from comparisons as small_n.
- id: declared_before_running
  guard: No discount rate is applied unless asked; when one is, the rate and the formula are printed.
- id: incomplete_period_excluded
  guard: The latest calendar month is dropped if the data does not run to its end, and the report says so.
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
  generator: avaloka.skills.datasets.customer_lifetime_value:dataset
  seed: 20261129
  planted_truth:
  - id: mature_ltv_12m
    kind: value
    description: planted mature_ltv_12m = 180.0
  - id: uplift_cohorts
    kind: set
    description: planted uplift_cohorts = ["2024-11", "2024-12", "2025-01"]
  - id: censored_cohorts
    kind: value
    description: planted censored_cohorts = 3
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- What is the 12-month value of a customer by acquisition month?
- Did the customers from the Q4 campaign turn out to be worth more?
- How much margin has the March cohort returned so far?
references:
- CLV
- cohort LTV
- cohort analysis
---
## Use when

The question is what a customer is worth over a horizon and whether that has
changed by when they were acquired: "What is our 12-month LTV?", "Are the
customers we signed last autumn worth more than the year before?". This is
historical, cohort-based LTV. A forward-looking probabilistic LTV (BG/NBD with
Gamma-Gamma) is the planned primitive `clv.bg_nbd`; until it lands the report
says "observed to date", never "predicted".

## Clarify first

- The margin rate (or a margin column); without one the answer is revenue.
- The horizon (12 months unless stated) and whether to discount.
- Whether the cohort is the first purchase month or a signup date column.

## Method

1. Cohort = each id's first month; age = months since cohort.
2. Cumulative margin per acquired customer by age, per cohort (SQL).
3. Horizon LTV for cohorts whose age reaches the horizon in complete months; the
   others are censored and get margin-to-date with their max age.
4. `recipe:compare_periods` across mature cohorts to name the movers.

## Statistical guards

See `checks`: censored cohorts are never extrapolated; margin not revenue;
per acquired customer; small cohorts flagged; discounting only when asked and
stated; an incomplete last month dropped.

## Report

Headline: "12-month LTV is <value> per acquired customer for cohorts <range>;
cohorts <list> are <x>% higher; <k> cohorts are too young to have a 12-month
figure." Cohort table (acquired, max age, margin to date, LTV12 or censored),
vintage lines of cumulative margin by age, caveats.
