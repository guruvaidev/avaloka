---
name: univariate-outliers
version: '1.0'
status: ready
description: List the values of one measure that sit far from the rest, using robust (median and MAD) thresholds
  that are not pulled by the outliers themselves, for review rather than deletion.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 24
- 44
- 85
roles:
  required:
  - role: measure
    hints:
    - amount
    - expense
    - reading
    - transaction_amount
    - duration
  optional:
  - role: dimension
    hints:
    - category
    - vendor
    - machine
    - merchant_category
    - department
  - role: unit_id
    hints:
    - line_id
    - transaction_id
    - reading_id
  - role: timestamp
    hints:
    - date
    - posted_at
    - timestamp
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: anomalies
  uses: recipe:anomalies
  lane: online
  after:
  - profile
- id: shape
  uses: primitive:scipy.stats.skew
  lane: online
  after:
  - anomalies
- id: robust_scale
  uses: primitive:scipy.stats.median_abs_deviation
  params:
    scale: normal
  lane: online
  after:
  - shape
- id: iqr_fences
  uses: primitive:numpy.percentile
  params:
    q:
    - 25
    - 75
    k: 1.5
  lane: online
  after:
  - robust_scale
- id: listing
  uses: sql:listing
  params:
    order_by: robust_z_desc
    limit: 200
  lane: online
  query: "WITH s AS (SELECT median({measure}) AS med, mad({measure}) AS mad FROM t)\nSELECT {unit_id}, {dimension},\
    \ {measure},\n       0.6745 * ({measure} - s.med) / s.mad AS robust_z\nFROM t, s WHERE abs(0.6745 * ({measure}\
    \ - s.med) / s.mad) > 3.5\nORDER BY abs(robust_z) DESC LIMIT 200\n"
  after:
  - iqr_fences
checks:
- id: outlier_share
  guard: The threshold uses the median and the MAD (scaled to the normal), never the mean and standard deviation,
    which the outliers themselves inflate. The robust-z cut (3.5 by default) and the IQR fences are printed with
    the counts each flags; a count without its rule is never shown. When a dimension exists, thresholds are computed
    within each group with at least 50 rows, because one vendor's normal is another's outlier.
- id: rank_test_when_skewed
  guard: When the measure is positive and its skew exceeds 2, the robust z is computed on log values; the report
    says so and shows the threshold in original units.
- id: rows_listed_not_deleted
  guard: Flagged rows are listed with their ids for review; nothing is removed from the data and no aggregate is
    recomputed without them unless asked.
- id: min_rows
  guard: Fewer than 50 rows is a refusal; a robust scale from fewer points is not stable.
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
  generator: avaloka.skills.datasets.univariate_outliers:dataset
  seed: 20261129
  planted_truth:
  - id: planted_outliers
    kind: value
    description: planted planted_outliers = 12
  - id: robust_z_threshold
    kind: value
    description: planted robust_z_threshold = 3.5
  - id: max_extra_flags
    kind: value
    description: planted max_extra_flags = 5
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which expense lines last quarter are far outside the normal range for their category?
- Are any readings from the pressure sensors implausible?
- Show me the card transactions that are extreme for their merchant category.
references:
- robust statistics
- outliers
- distributions
---
## Use when

One column has values that should not be there and the question is which: "Which
expense lines are unusually large?", "Which sensor readings are out of range?". Not
for anomalies that are only visible against several columns at once (that is the
isolation-forest skill), not for runs over time where the baseline moves (use
`sensor_stream_anomalies`), not for context-aware transaction fraud.
Several measures at once, or outliers defined jointly across columns, are the deep skill `anomaly-iforest`; this skill is one column at a time.

## Clarify first

- Which measure, if several numeric columns fit.
- Whether thresholds should be per group (vendor, machine) or global.
- Whether a known legitimate tail exists (year-end invoices, bulk orders) that should
  be excluded from flagging.

## Method

1. `recipe:profile` and `recipe:anomalies` for the first pass and the row count.
2. Skew; log-transform positive, skewed measures.
3. Robust z = 0.6745 × (x − median) / MAD; flag |z| > 3.5. The IQR rule (1.5 × IQR
   fences) runs alongside and its count is shown as the looser alternative.
4. Per-group thresholds when a dimension with groups of 50+ rows exists.
5. List flagged rows with id, value, group and robust z, largest first.

## Statistical guards

See `checks`: median/MAD not mean/SD; log when skewed; thresholds printed with counts;
list for review, never delete; per-group when possible; fifty-row minimum.

## Report

Headline: "<count> of <rows> values exceed robust z 3.5 (<threshold> in <unit>);
the IQR rule flags <count_iqr>." Then the flagged table, a histogram with both
thresholds drawn, and caveats (log scale used, groups too small for their own threshold).
