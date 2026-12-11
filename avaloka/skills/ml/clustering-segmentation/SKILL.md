---
name: clustering-segmentation
version: '1.0'
status: ready
description: Find natural groups of customers, stores or products from their behaviour, choosing the number of groups
  from the data and reporting each group's size and defining traits.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 39
roles:
  required:
  - role: unit_id
    hints:
    - customer_id
    - store_id
    - sku
  - role: measure
    hints:
    - orders_per_month
    - avg_basket
    - days_since_last
    - discount_share
    - spend
  optional:
  - role: dimension
    hints:
    - region
    - plan
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: transform
  uses: primitive:sklearn.preprocessing.StandardScaler
  params:
    log1p_skewed: true
  lane: online
  after:
  - profile
- id: sweep_k
  uses: primitive:sklearn.cluster.KMeans
  params:
    k:
    - 2
    - 8
    n_init: 5
  lane: online
  after:
  - transform
- id: choose_k
  uses: primitive:sklearn.metrics.silhouette_score
  lane: online
  after:
  - sweep_k
- id: stability
  uses: primitive:sklearn.cluster.KMeans
  params:
    second_seed: true
    agreement: adjusted_rand
  lane: online
  after:
  - choose_k
- id: traits
  uses: sql:traits
  params:
    per_cluster:
    - count
    - median_of_each_feature
  lane: online
  query: '-- {dimension} is the cluster label the k-means step wrote back onto the rows

    SELECT {dimension} AS cluster, count(*) AS members, median({measure}) AS median_measure

    FROM t GROUP BY 1 ORDER BY members DESC

    '
  after:
  - stability
checks:
- id: unit_consistency
  guard: Features are standardised (and skewed monetary features log-transformed) before distances are computed;
    raw currency never drives the clusters.
- id: declared_before_running
  guard: The number of clusters is the silhouette maximum over k = 2..8, never a number the asker supplied; the
    whole silhouette curve is reported.
- id: robustness_cross_check
  guard: Two seeds must agree (adjusted Rand ≥ 0.9) at the chosen k, else the segmentation is reported as unstable.
- id: effect_size_reported
  guard: Each segment is reported with its size and the median of every feature; a segment under 5% of rows is flagged
    as possibly outliers.
- id: leakage_safe_split
  guard: Identifier columns are excluded from the feature set.
- id: causal_wording
  guard: Segments describe behaviour; the report never says a segment "causes" an outcome.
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
  generator: avaloka.skills.datasets.clustering_segmentation:dataset
  seed: 20261129
  planted_truth:
  - id: k
    kind: value
    description: planted k = 4
  - id: min_ari
    kind: value
    description: planted min_ari = 0.9
  - id: segment_sizes
    kind: set
    description: planted segment_sizes = [400, 400, 400, 400]
  public:
  - name: UCI Wholesale Customers
    url: https://archive.ics.uci.edu/dataset/292/wholesale+customers
    spdx: CC-BY-4.0
    attribution: Cardoso, M. (2013). Wholesale customers. UCI Machine Learning Repository. doi:10.24432/C5030X
questions:
- Segment our customers by how they buy, not by who we think they are.
- How many distinct store archetypes are in this network?
- Which group is the discount-driven one, and how big is it?
references:
- k-means
- silhouette
- cluster validation
- customer segmentation
---
## Use when

"What kinds of customers do we have?" with no label to learn: behavioural segments
from an order history, store archetypes, product groups. For rule-based scoring on
recency/frequency/monetary use `rfm_segmentation`; for a labelled outcome use a classifier.

## Clarify first

- Which measures describe behaviour (and which are identifiers or outcomes to exclude).
- Whether the asker has a number of segments in mind — it is recorded, not used.
- The population: active customers only, or everyone.

## Method

1. Profile; drop ids; log1p skewed measures; standardise.
2. K-means for k = 2..8 with five initialisations each; silhouette per k.
3. The chosen k is the silhouette maximum; a second seed must agree (adjusted Rand).
4. Per-segment counts and medians; a two-feature scatter coloured by segment.

## Statistical guards

See `checks`: scale first, k from the data, stability required, sizes and traits per
segment, ids excluded, descriptive wording only.

## Report

Headline: "<k> segments; the largest (<n>) orders <x> times a month with a basket of
<y>; the smallest (<m>) ..." Then the trait table, the silhouette curve, the scatter,
and caveats (stability score, tiny segments).
