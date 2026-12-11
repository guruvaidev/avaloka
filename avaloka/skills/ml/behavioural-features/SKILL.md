---
name: behavioural-features
version: '1.0'
status: ready
description: Turn an event or order log into per-entity features (recency, frequency, monetary, tenure, gap, recent
  trend) as of a stated date, with nothing from after that date allowed in.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 78
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - account_id
    - user_id
    - machine_id
  - role: timestamp
    hints:
    - event_date
    - order_date
    - timestamp
  optional:
  - role: measure
    hints:
    - amount
    - quantity
    - revenue
    - duration
  - role: outcome
    hints:
    - churned
    - converted
    - failed
  - role: dimension
    hints:
    - channel
    - product
    - event_type
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: features
  uses: sql:features
  params:
    filter: event_time <= as_of
    features:
    - recency_days
    - frequency
    - monetary
    - tenure_days
    - mean_gap_days
    - recent_trend
  lane: sampled_online
  query: |
    WITH e AS (SELECT * FROM t WHERE {timestamp} <= $as_of),
    gaps AS (
      SELECT {unit_id}, {timestamp},
             datediff('day', lag({timestamp}) OVER (PARTITION BY {unit_id} ORDER BY {timestamp}), {timestamp}) AS gap,
             row_number() OVER (PARTITION BY {unit_id} ORDER BY {timestamp} DESC) AS recency_rank
      FROM e)
    SELECT e.{unit_id},
           datediff('day', max(e.{timestamp}), $as_of) AS recency_days,
           count(*) AS frequency,
           sum(e.{measure}) AS monetary,
           datediff('day', min(e.{timestamp}), $as_of) AS tenure_days,
           avg(g.gap) AS mean_gap_days,
           count(*) FILTER (WHERE g.recency_rank <= 3) - count(*) FILTER (WHERE g.recency_rank BETWEEN 4 AND 6) AS recent_trend
    FROM e JOIN gaps g USING ({unit_id}, {timestamp})
    GROUP BY 1
  after:
  - profile
- id: bands
  uses: primitive:pandas.qcut
  params:
    q: 4
  lane: online
  after:
  - features
- id: single_feature_signal
  uses: primitive:sklearn.metrics.roc_auc_score
  lane: online
  after:
  - bands
checks:
- id: as_of_date
  guard: Every feature is computed with an explicit as-of date that appears in the SQL and the report; "today" is
    never implied. Rows after the as-of date are excluded by the SQL filter; the count of such rows in the log is
    reported so the exclusion is visible. When a label is built, its window starts after the as-of date and never
    overlaps the feature window.
- id: duplicates
  guard: The output has exactly one row per id; an id with no events before the as-of date is absent, not zero-filled
    silently.
- id: monotone_bins
  guard: Bands are quantile cuts on the as-of population and the report shows the count per band.
- id: rank_test_when_skewed
  guard: Monetary totals are log-transformed before any model and reported in currency in the table.
outputs:
- table
- metric
- report_section
swarm:
  lanes:
  - online
  - sampled_online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.behavioural_features:dataset
  seed: 20261129
  planted_truth:
  - id: as_of
    kind: label
    description: planted as_of = "2025-10-01"
  - id: features
    kind: set
    description: planted features = ["recency_days", "frequency", "monetary", "tenure_days", "mean_gap_days", "recent_trend"]
  - id: min_recency_auc
    kind: value
    description: planted min_recency_auc = 0.75
  - id: post_as_of_events_used
    kind: value
    description: planted post_as_of_events_used = 0
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Build recency, frequency and tenure per customer as of 30 September.
- Which single behaviour best separates customers who stopped ordering?
- Give me the features for a churn model without peeking at the future.
references:
- feature engineering
- recency-frequency
- target leakage
---
## Use when

The data is a log (orders, logins, sensor events) and the question needs one row per
customer or machine: "build the churn features", "what does each customer look like
as of quarter end?". Feeds `classification_with_baseline`, `rfm_segmentation` and the
deep `churn` skill, which owns the churn label and model.

## Clarify first

- The as-of date (the moment the features pretend to be computed).
- The label window after it, if a label is wanted.
- Which measure is "monetary" when several amounts exist.

## Method

1. Profile; choose the as-of date.
2. One SQL pass filtered to events at or before the as-of date: recency, frequency,
   monetary, tenure, mean inter-event gap, recent trend (last three versus prior three).
3. Quantile bands with counts.
4. Single-feature AUC against the label when one exists, so the strongest feature is known
   before any model.

## Statistical guards

See `checks`: an explicit as-of date in the SQL; future rows excluded and counted;
label window after the as-of date; one row per id; quantile bands with counts;
monetary logged.

## Report

The feature table (one row per id), the band counts, single-feature AUCs, and caveats
(ids with no history, rows after the as-of date excluded).
