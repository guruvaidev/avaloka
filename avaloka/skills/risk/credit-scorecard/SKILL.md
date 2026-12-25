---
name: credit-scorecard
version: '1.0'
status: ready
description: Build and validate a credit scorecard the way a model-risk reviewer expects, with a leakage audit first,
  monotone Weight-of-Evidence bins, Information Value ranking, a logistic model on WoE features, and Gini and KS
  on an out-of-time slice.
domain: risk
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 86
- 88
roles:
  required:
  - role: outcome
    hints:
    - default
    - bad
    - defaulted
    - delinquent_90
    - charged_off
  - role: measure
    hints:
    - income
    - debt_to_income
    - utilisation
    - loan_amount
    - credit_history_months
  - role: timestamp
    hints:
    - application_date
    - origination_date
    - vintage
    - booked_month
  optional:
  - role: dimension
    hints:
    - purpose
    - employment_status
    - housing
    - product
  - role: unit_id
    hints:
    - application_id
    - account_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: leakage
  uses: primitive:avaloka.stats.detect_target_leakage
  lane: online
  after:
  - profile
- id: single_feature_auc
  uses: primitive:sklearn.metrics.roc_auc_score
  params:
    exclude_above: 0.95
  lane: online
  after:
  - leakage
- id: oot_split
  uses: sql:oot_split
  params:
    train: earlier_vintages
    validate: latest_vintages
    share: 0.25
  lane: online
  query: "WITH cut AS (SELECT quantile_disc({timestamp}, 0.75) AS cut_date FROM t)\nSELECT {unit_id} AS application_id,\
    \ {timestamp} AS application_date, {outcome} AS bad, {measure} AS feature_value,\n       CASE WHEN {timestamp}\
    \ >= cut.cut_date THEN 'validate' ELSE 'train' END AS split\nFROM t, cut\n"
  after:
  - single_feature_auc
- id: bins
  uses: primitive:pandas.qcut
  params:
    max_bins: 8
    min_bin_share: 0.05
    min_bads_per_bin: 30
    enforce_monotone: true
  lane: online
  after:
  - oot_split
- id: woe_iv
  uses: sql:woe_iv
  params:
    woe: ln(good share / bad share)
    iv_threshold: 0.1
  lane: online
  query: "-- one feature at a time ({measure}); decile bins on the training slice, WoE and IV per bin\nWITH train\
    \ AS (SELECT * FROM oot_split WHERE split = 'train'),\n     binned AS (SELECT ntile(10) OVER (ORDER BY feature_value)\
    \ AS bin, bad FROM train),\n     cells AS (\n  SELECT bin, count(*) AS n, sum(CAST(bad AS INTEGER)) AS bads,\
    \ count(*) - sum(CAST(bad AS INTEGER)) AS goods\n  FROM binned GROUP BY 1),\n     shares AS (\n  SELECT bin,\
    \ n, bads, goods,\n         goods * 1.0 / sum(goods) OVER () AS good_share,\n         bads * 1.0 / sum(bads)\
    \ OVER () AS bad_share,\n         n * 1.0 / sum(n) OVER () AS row_share\n  FROM cells),\n     woe AS (\n  SELECT\
    \ bin, n, bads, row_share, ln(good_share / bad_share) AS woe,\n         sum((good_share - bad_share) * ln(good_share\
    \ / bad_share)) OVER () AS iv\n  FROM shares)\nSELECT bin, n, bads, woe, iv FROM woe\nWHERE row_share >= 0.05\
    \ AND bads >= 30\nORDER BY bin\n"
  after:
  - bins
- id: logit
  uses: primitive:statsmodels.Logit
  params:
    features: woe_of_selected
  lane: online
  after:
  - woe_iv
- id: gini
  uses: primitive:sklearn.metrics.roc_auc_score
  params:
    gini: 2*auc-1
    true: validate
  lane: online
  after:
  - logit
- id: ks
  uses: primitive:scipy.stats.ks_2samp
  params:
    goods_vs_bads: scores
    true: validate
  lane: online
  after:
  - gini
checks:
- id: leakage_safe_split
  guard: Before any binning, every candidate is screened with the leakage detector and by single-feature AUC on
    the training slice; a feature above 0.95 AUC or flagged as near-deterministic (a collections or write-off status)
    is excluded and named.
- id: out_of_time_validation
  guard: Validation is the latest vintages by application date, never a random split, so the Gini and KS reflect
    what the scorecard will see; the cut date and both sample sizes are reported.
- id: monotone_bins
  guard: Numeric features are binned into at most 8 quantile bins, each with at least 5% of rows and 30 bads, merged
    until the bad rate is monotone in the bin order; a feature that cannot be made monotone is dropped and named.
- id: declared_before_running
  guard: Only features with Information Value above 0.1 enter the model, and features above 0.5 are flagged as suspiciously
    strong and re-checked for leakage.
- id: min_rows
  guard: The training slice must have at least 20 bads per feature in the model, else features are dropped in IV
    order or the step refuses.
- id: effect_size_reported
  guard: Gini and KS are reported with the validation counts of goods and bads; neither is a headline on fewer than
    50 bads.
- id: scope_limit_stated
  guard: The sample contains only booked applicants, so the report states that performance on rejected applicants
    is unknown and the scorecard is not validated for them.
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
  generator: avaloka.skills.datasets.credit_scorecard:dataset
  seed: 20261129
  planted_truth:
  - id: strong_features
    kind: set
    description: planted strong_features = ["debt_to_income", "utilisation", "credit_history_months"]
  - id: leak_column
    kind: label
    description: planted leak_column = "collections_status"
  - id: min_gini_oot
    kind: value
    description: planted min_gini_oot = 0.4
  - id: min_ks_oot
    kind: value
    description: planted min_ks_oot = 0.3
  public:
  - name: UCI Statlog German Credit
    url: https://archive.ics.uci.edu/dataset/144/statlog+german+credit+data
    spdx: CC-BY-4.0
    attribution: Hofmann, H. (1994). Statlog (German Credit Data). UCI Machine Learning Repository. doi:10.24432/C5NC77
  - name: UCI Default of Credit Card Clients
    url: https://archive.ics.uci.edu/dataset/350/default+of+credit+card+clients
    spdx: CC-BY-4.0
    attribution: Yeh, I-C. (2009). Default of Credit Card Clients. UCI Machine Learning Repository. doi:10.24432/C55S3H
questions:
- Which application features predict default, and are any of them leaking the outcome?
- What is the scorecard's Gini on the most recent quarter of applications?
- Show me the Weight-of-Evidence bins for debt-to-income.
references:
- credit scoring
- WoE
- KS/Gini
- target leakage
- logistic regression
---
## Use when

The question is about predicting default or delinquency at application or account
level in a form a reviewer can read bin by bin: "Build a scorecard for 90-day
delinquency", "Which applicant features carry information about default, and is any
of them a leak?". Not for transaction fraud (that is the deep `fraud` skill), not for
a black-box classifier where interpretability is not required (use
`classification_with_baseline`).

## Clarify first

- The bad definition (days past due, write-off) and the performance window.
- The application-date column, so the out-of-time slice is the latest vintages.
- Which columns are known only after booking (collections status, write-off flag);
  these are leaks and are excluded even if the detector misses them.

## Method

1. `recipe:profile`; the leakage detector and single-feature AUC exclude post-outcome columns.
2. Out-of-time split: the latest 25% of applications by date are held out.
3. Quantile bins per numeric feature, merged until the bad rate is monotone, each bin
   with at least 5% of rows and 30 bads; WoE and IV per feature on the training slice.
4. Features with IV > 0.1 enter a logistic regression on their WoE values.
5. Scores on the out-of-time slice: Gini = 2·AUC − 1 and the KS statistic between the
   score distributions of goods and bads, each with its sample sizes.

## Statistical guards

See `checks`: leakage audit before binning; out-of-time, never random; monotone bins with
minimum rows and bads; IV thresholds both ways; bads per feature; sizes beside Gini and KS;
the reject-inference caveat.

## Report

Headline: "Out-of-time Gini <g> and KS <ks> on <n_val> applications (<bads> bads); <k>
features selected by IV; <leak> excluded as a leak." IV ranking, bin table with WoE,
coefficients, the KS curve, and caveats.
