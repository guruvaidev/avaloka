---
name: rfm-segmentation
version: '1.0'
status: ready
description: Score every customer on recency, frequency and net monetary value by rank quintiles as of a stated
  date, and name the behavioural segments with their sizes and value.
domain: customer
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 39
- 58
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - account_id
    - buyer_id
  - role: timestamp
    hints:
    - order_date
    - invoice_date
    - purchase_date
  - role: measure
    hints:
    - amount
    - revenue
    - total
    - net_amount
  optional:
  - role: key
    hints:
    - order_id
    - invoice_no
    - transaction_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: per_customer
  uses: sql:per_customer
  params:
    aggregates:
    - max_date
    - count_distinct_orders
    - sum_amount
    purchases_only_for_recency_frequency: true
  lane: online
  query: |
    SELECT {unit_id},
           max({timestamp}) FILTER (WHERE {measure} > 0) AS last_purchase,
           count(DISTINCT {key}) FILTER (WHERE {measure} > 0) AS frequency,
           sum({measure}) AS monetary
    FROM t GROUP BY 1
  after:
  - profile
- id: quintiles
  uses: primitive:pandas.qcut
  params:
    bins: 5
    rank_method: first
  lane: online
  after:
  - per_customer
- id: segment_profile
  uses: recipe:segment
  params:
    dimension: segment
    measure: monetary
  lane: online
  after:
  - quintiles
checks:
- id: as_of_date
  guard: Recency is measured from a stated as-of date (the data's last date unless the user names one); the date
    appears in the report.
- id: monotone_bins
  guard: R, F and M scores are rank quintiles with ties broken by order so every score has a fifth of customers;
    raw thresholds are shown beside each score.
- id: unit_consistency
  guard: Monetary is the net of negative lines; recency and frequency count purchase lines only, and the refund
    share is reported.
- id: min_rows
  guard: Fewer than 100 customers is a refusal because quintiles of fewer than 20 customers are not stable.
- id: effect_size_reported
  guard: Every segment is reported with its customer count and share, including the residual "other" bucket, which
    is never hidden.
- id: causal_wording
  guard: Segments describe past behaviour; the report never says a segment "will" buy or churn (that is a model,
    see churn and repeat_purchase).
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
  generator: avaloka.skills.datasets.rfm_segmentation:dataset
  seed: 20261129
  planted_truth:
  - id: segment_sizes
    kind: value
    description: 'planted segment_sizes = {"champions": 160, "loyal": 320, "at_risk": 160, "lost": 160}'
  - id: highest_monetary_segment
    kind: label
    description: planted highest_monetary_segment = "champions"
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Segment our customers by recency, frequency and spend.
- How many customers used to buy often but have gone quiet?
- Which segment carries most of our revenue?
references:
- RFM
- customer segmentation
---
## Use when

The question asks who the best, loyal, slipping or lost customers are from an
order history: "Which customers should the win-back campaign target?", "How many
champions do we have and what are they worth?". Not for predicting who leaves
(the `churn` deep skill), not for segments from many behaviours at once
(`clustering_segmentation`).

## Clarify first

- The as-of date, when the data's last date is not what the user means.
- Which amount column is net of refunds, if more than one exists.
- Whether frequency counts orders or order lines (an order id makes this exact).

## Method

1. `recipe:profile` for roles, the date range and the share of negative amounts.
2. Per customer: last purchase date, distinct purchase orders, net amount (SQL).
3. Recency = days from the as-of date; R, F, M = rank quintiles 1–5 (5 best).
4. Rules: champions R5 and F≥4; at_risk R≤2 and F≥4; lost R≤2 and F≤3; loyal R3–4
   and F≥2; everything else is "other". The thresholds behind each score are printed.
5. `recipe:segment` on monetary by segment for the value table.

## Statistical guards

See `checks`: stated as-of date; rank quintiles with ties broken; refunds netted
and excluded from recency and frequency; a 100-customer floor; sizes for every
segment including "other"; descriptive wording only.

## Report

Headline: "<n> customers as of <date>: <k> champions (<share>) hold <share of
net revenue>; <m> at risk." Segment table (count, share, mean monetary, mean
recency), the R/F/M threshold table, a bar chart of segment sizes, caveats
(refund share, customers with one purchase, the as-of date).
