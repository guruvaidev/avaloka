# Avaloka skill catalogue

One row per `avaloka/skills/<domain>/<name>/SKILL.md`, rendered by
`python -m avaloka.skills.catalog --write`; `tests/skills/test_breadth.py` fails when stale.

**Level** is the planner's coarse routing key. **Status** is `ready` when every step
resolves to a primitive that is on disk (`avaloka.skills.primitives`, status
`implemented`) **and** the skill's seeded generator proves its reference method
recovers the planted truth (`tests/skills/test_breadth.py`, with a golden under
`tests/skills/golden/`). `planned` means a named primitive is missing; those are the
developer backlog in `BACKLOG.md`. The schema is `avaloka/skills/schema.py`
(design `docs/design/1.7-ANALYSIS-SKILLS.md`, extended by the v1.1 list in this PR).

**Blogs** are indices into the 100 product-value blogs. **Topics** are course-topic
names from `TOPICS.md` (names only, cited by course). Public datasets a skill names
are the licence-checked rows of `PUBLIC_DATASETS.md`.

**112 skills** · planned 19 · ready 93

Levels: data_engineering 18, data_science 60, ml 17, statistics 17

Domains: adtech 4, customer 5, data_engineering 17, econometrics 11, finance 11, general 1, healthcare 2, hr 3, marketing 7, ml 15, operations 9, risk 2, statistics 14, subscription 1, supply_chain 1, time_series 9

| # | skill | domain | level | blogs | topics | status |
|---|---|---|---|---|---|---|
| 1 | adtech-supply-demand | adtech | statistics |  | Auction theory basics; Fill rate and yield management; Reserve prices; Budget pacing; Time-of-day effects | planned (fill_rate, bid_density, floor_price_effect, pacing) |
| 2 | bid-landscape-floor | adtech | data_science | 16 | demand estimation; elasticity | planned (floor_price_effect) |
| 3 | campaign-pacing | adtech | data_science | 16,33 | forecast accuracy; period comparison | ready |
| 4 | reach-frequency | adtech | data_science | 16,19 | distributions; descriptive statistics | ready |
| 5 | cohort-ltv-curves | customer | data_science | 38,25 | cohort analysis; retention curves; cohorts | ready |
| 6 | customer-lifetime-value | customer | data_science | 38,60 | CLV; cohort LTV; cohort analysis | ready |
| 7 | market-basket-affinity | customer | data_science | 58,59 | association rules; lift | ready |
| 8 | repeat-purchase | customer | data_science | 1,3,58 | repeat purchase; survival of first buyers; Wilson interval | ready |
| 9 | rfm-segmentation | customer | data_science | 39,58 | RFM; customer segmentation | ready |
| 10 | cdc-reconciliation | data_engineering | data_engineering | 49 | change data capture; reconciliation; control totals | ready |
| 11 | data-contract-checks | data_engineering | data_engineering | 73,92 | data contracts; schema evolution; data quality dimensions | ready |
| 12 | data-profiling-quality | data_engineering | data_engineering | 17,19,92,93,96 | data profiling; data quality dimensions; missing data mechanisms | ready |
| 13 | duplicate-detection | data_engineering | data_engineering | 24 | deduplication; record linkage; blocking | ready |
| 14 | entity-resolution | data_engineering | data_engineering | 34,47 | record linkage; blocking; data integration | planned (entity_resolution) |
| 15 | fanout-join-audit | data_engineering | data_engineering | 49,34 | join cardinality; grain; reconciliation | ready |
| 16 | header-layout-repair | data_engineering | data_engineering | 27,92,96 | semi-structured spreadsheets; data wrangling | ready |
| 17 | incremental-load-watermark | data_engineering | data_engineering | 33,62 | incremental ETL; idempotent loads; change data capture | ready |
| 18 | job-cost-estimate | data_engineering | data_engineering | 16,19,61,81 | query cost; partitioning | planned (storage.partition_stats, compute.cost_model) |
| 19 | join-key-discovery | data_engineering | data_engineering | 34,49 | inclusion dependencies; key discovery; join cardinality | ready |
| 20 | large-scale-aggregation-plan | data_engineering | data_engineering | 16,19,20,81 | partitioning; query cost | planned (compute.cost_model) |
| 21 | measure-disambiguation | data_engineering | data_engineering | 40,72 | semantic layer; metric definitions | ready |
| 22 | missing-value-audit | data_engineering | data_engineering | 93 | missing data mechanisms; imputation; data quality dimensions | ready |
| 23 | partition-cost-estimate | data_engineering | data_engineering | 16,81 | partitioning; query cost | planned (storage.partition_stats) |
| 24 | pii-detection | data_engineering | data_engineering | 52,55 | data privacy; de-identification; k-anonymity | ready |
| 25 | scd-history-tracking | data_engineering | data_engineering | 94,95 | slowly changing dimensions; dimensional modelling; data quality dimensions | ready |
| 26 | schema-mapping | data_engineering | data_engineering | 34,47 | schema matching; data integration; schema evolution | planned (schema.embedding_match) |
| 27 | difference-in-differences | econometrics | data_science | 1,37 | difference-in-differences; parallel trends; panel data; fixed effects | ready |
| 28 | event-study | econometrics | data_science | 37 | event studies; abnormal returns; OLS | ready |
| 29 | heterogeneous-effects | econometrics | data_science | 36 | uplift modelling; CATE; experimental design | planned (uplift_estimate) |
| 30 | instrumental-variables | econometrics | data_science | 42 | instrumental variables; 2SLS; demand estimation | ready |
| 31 | logistic-drivers | econometrics | data_science | 31,32,97 | logistic regression; odds ratios | ready |
| 32 | ols-diagnostics | econometrics | data_science | 26 | OLS; regression diagnostics; multicollinearity | ready |
| 33 | panel-fixed-effects | econometrics | data_science | 46,29 | panel data; fixed effects; OLS | ready |
| 34 | price-elasticity | econometrics | data_science | 1,59,64 | demand estimation; elasticity; fixed effects | ready |
| 35 | propensity-matching | econometrics | data_science | 20,66 | propensity scores; matching; logistic regression | ready |
| 36 | regression-discontinuity | econometrics | data_science | 64 | regression discontinuity | ready |
| 37 | synthetic-control | econometrics | data_science | 37,66 | synthetic control; panel data | planned (causal.synthetic_control) |
| 38 | budget-variance-drivers | finance | data_science | 22,27 | variance analysis; waterfall; period comparison | ready |
| 39 | cash-flow-forecast | finance | data_science | 41,60 | cash forecasting; seasonality; exponential smoothing; prediction intervals; forecast accuracy | ready |
| 40 | collections-dso-cohorts | finance | data_science | 25 | receivables; DSO; cohorts; cohort analysis | ready |
| 41 | expense-anomalies | finance | data_science | 24 | audit analytics; Benford's law; outliers; robust statistics | ready |
| 42 | fraud | finance | data_science |  | Anomaly detection; Isolation forests; Entity resolution and record linkage; Graph analytics for fraud; Precision and recall under class imbalance | planned (entity_resolution, velocity_features, isolation_forest, rules_engine, graph_components, fraud_vote) |
| 43 | kpi-tie-out | finance | data_science | 28,6,71 | reconciliation; control totals; period comparison | ready |
| 44 | month-over-month-movers | finance | data_science | 23 | period comparison; movers; year-over-year | ready |
| 45 | pnl-ledger | finance | data_engineering |  | Double-entry bookkeeping; Trial balance; Chart of accounts and roll-ups; Variance analysis; Journal entry testing | planned (trial_balance, pnl_rollup, variance_vs_prior, journal_anomalies) |
| 46 | revenue-recognition-checks | finance | data_science | 28,60 | revenue recognition; deferred revenue; reconciliation | ready |
| 47 | saas-metrics | finance | data_science | 60,9 | SaaS metrics; MRR; CAC; cohort analysis | ready |
| 48 | stress-scenario-grid | finance | data_science | 90,17 | scenario analysis; sensitivity | ready |
| 49 | anomaly-iforest | general | data_science |  | Robust statistics and MAD; Isolation forests; Seasonal decomposition; Contextual versus point anomalies; Multiple comparisons | planned (seasonal_residual, robust_z, isolation_forest, contamination_check) |
| 50 | billing-equivalence | healthcare | statistics | 51 | equivalence; cost comparison; equivalence testing (TOST) | ready |
| 51 | readmission-risk-baseline | healthcare | ml | 54,56 | clinical risk models; baselines; supervised classification; disclosure control | ready |
| 52 | attrition-drivers | hr | data_science | 97 | attrition; logistic drivers; privacy; logistic regression; odds ratios | ready |
| 53 | pay-equity | hr | data_science | 97 | pay equity regression; OLS; regression diagnostics; privacy | ready |
| 54 | tenure-cohorts | hr | data_science | 97 | headcount; tenure cohorts; cohort analysis; retention curves | ready |
| 55 | ab-test-design | marketing | data_science | 36 | experimental design; MDE; power analysis; sample size | ready |
| 56 | ab-test-readout | marketing | data_science | 36 | A/B analysis; SRM; peeking; experimental design | ready |
| 57 | campaign-pre-post | marketing | data_science | 37 | pre-post with seasonal control; period comparison; seasonal comparison | ready |
| 58 | funnel-conversion | marketing | data_science | 36,64 | funnel analysis; conversion rates; proportion tests | ready |
| 59 | marketing-mix-model | marketing | data_science | 42 | marketing mix modelling; adstock; seasonality | planned (mmm.adstock_saturation) |
| 60 | multitouch-attribution | marketing | data_science | 42 | attribution; Shapley; association vs causation | ready |
| 61 | nps-survey-analysis | marketing | data_science | 93 | survey analysis; NPS; bootstrap | ready |
| 62 | behavioural-features | ml | ml | 78 | feature engineering; recency-frequency; target leakage | ready |
| 63 | class-imbalance | ml | ml | 14,86 | class imbalance; macro F1; supervised classification; baselines | ready |
| 64 | classification-with-baseline | ml | ml | 8,14,32,56,86 | supervised classification; baselines; target leakage; cross-validation | ready |
| 65 | clustering-segmentation | ml | ml | 39 | k-means; silhouette; cluster validation; customer segmentation | ready |
| 66 | conformal-intervals | ml | ml | 41 | conformal prediction; prediction intervals; cross-validation | ready |
| 67 | document-to-table | ml | ml | 27,92 | data wrangling; semi-structured spreadsheets | planned (semantic.extract_table) |
| 68 | free-text-theme-summary | ml | ml | 93 | survey analysis; NPS | planned (semantic.summarise_themes) |
| 69 | leakage-audit | ml | ml | 10,88 | target leakage; train-test contamination; supervised classification | ready |
| 70 | model-drift-monitoring | ml | ml | 84 | distribution drift; PSI; model selection | ready |
| 71 | model-explainability | ml | ml | 80,26 | permutation importance; partial dependence; model selection | ready |
| 72 | model-family-comparison | ml | ml | 80,13 | model selection; bias-variance; cross-validation; baselines | ready |
| 73 | regression-with-baseline | ml | ml | 26,8 | supervised regression; baselines; bias-variance | ready |
| 74 | text-classification-baseline | ml | ml | 93 | text classification; bag of words; baselines | planned (text.embed) |
| 75 | text-column-classification | ml | ml | 93,35 | text classification; bag of words | planned (semantic.classify_text) |
| 76 | validation-design | ml | ml | 79 | cross-validation; temporal splits; train-test contamination | ready |
| 77 | defect-rate-comparison | operations | data_science | 46 | process comparison; proportions; Wilson interval; multiple comparisons | ready |
| 78 | inventory-abc-xyz | operations | data_science | 47,45 | ABC/XYZ classification; variability; descriptive statistics | ready |
| 79 | late-delivery-root-cause | operations | data_science | 43 | root cause; segment × factor; contingency tables; chi-square | ready |
| 80 | lead-time-variability | operations | data_science | 47 | lead time; variability; Kruskal-Wallis; Mann-Whitney; robust statistics | ready |
| 81 | maintenance-failure-risk | operations | data_science | 48 | predictive maintenance; survival; baselines; temporal splits; target leakage | ready |
| 82 | safety-stock | operations | data_science | 47 | safety stock; service level; lead time; variability | ready |
| 83 | sku-trend-ranking | operations | data_science | 45 | trend ranking; slope estimation; FDR; OLS | ready |
| 84 | spc-control-charts | operations | data_science | 44,46 | SPC; control charts; capability; autocorrelation | ready |
| 85 | supplier-risk-scoring | operations | data_science | 47 | lead time; variability | ready |
| 86 | claims-frequency-severity | risk | data_science | 87 | claims modelling; GLM; proportions | ready |
| 87 | credit-scorecard | risk | data_science | 86,88 | credit scoring; WoE; KS/Gini; target leakage; logistic regression | ready |
| 88 | anova-group-differences | statistics | statistics | 46 | ANOVA; post-hoc comparisons; Kruskal-Wallis; multiple comparisons | ready |
| 89 | bootstrap-intervals | statistics | statistics | 36,41 | bootstrap; confidence intervals; robust statistics | ready |
| 90 | chi-square-independence | statistics | statistics | 31,43 | contingency tables; chi-square; association vs causation | ready |
| 91 | correlation-analysis | statistics | statistics | 42,31 | correlation; association vs causation; confounding | ready |
| 92 | distribution-shape | statistics | statistics | 51,19 | descriptive statistics; distributions; robust statistics | ready |
| 93 | equivalence-test | statistics | statistics | 51 | equivalence testing (TOST); equivalence; two-sample t-test | ready |
| 94 | multiple-testing-correction | statistics | statistics | 46,24 | multiple comparisons; FDR; two-sample t-test | ready |
| 95 | paired-comparison | statistics | statistics | 37,62 | paired t-test; Wilcoxon signed-rank; distributions | ready |
| 96 | power-sample-size | statistics | statistics | 36 | power analysis; sample size; experimental design; MDE | ready |
| 97 | proportion-comparison | statistics | statistics | 36,46 | proportion tests; Wilson interval; contingency tables | ready |
| 98 | simpsons-paradox-check | statistics | statistics | 6,75 | confounding; Simpson's paradox; contingency tables | ready |
| 99 | small-group-suppression | statistics | statistics | 97,52 | disclosure control; k-anonymity; data privacy | ready |
| 100 | two-sample-comparison | statistics | statistics | 46,51 | two-sample t-test; Mann-Whitney; distributions; robust statistics | ready |
| 101 | univariate-outliers | statistics | statistics | 24,44,85 | robust statistics; outliers; distributions | ready |
| 102 | churn | subscription | ml |  | Binary classification with imbalanced classes; Leakage and target proxies; Permutation importance; Calibration and Brier score; Survival analysis and Kaplan-Meier | planned (tabular_classifier, driver_importance, survival_curve, calibration_check) |
| 103 | demand-forecast | supply_chain | statistics |  | Time series decomposition; Exponential smoothing and ETS; Rolling-origin evaluation; Safety stock and reorder points; Censored demand | planned (stockout_censoring, naive_seasonal_baseline, ets_forecast, backtest, reorder_point) |
| 104 | changepoint-detection | time_series | data_science | 18,44 | changepoints; CUSUM; robust statistics | ready |
| 105 | forecast-backtest | time_series | data_science | 41 | rolling-origin evaluation; forecast accuracy; baselines; temporal splits | ready |
| 106 | forecast-with-intervals | time_series | data_science | 41 | exponential smoothing; ARIMA; prediction intervals; conformal prediction; baselines | ready |
| 107 | intermittent-demand | time_series | data_science | 45 | intermittent demand; Croston; forecast accuracy | ready |
| 108 | period-gap-audit | time_series | data_science | 30 | time-series completeness; data quality dimensions | ready |
| 109 | seasonality-detection | time_series | data_science | 37,45 | seasonality; autocorrelation | ready |
| 110 | sensor-stream-anomalies | time_series | data_science | 44 | rolling statistics; anomaly detection; robust statistics; outliers | ready |
| 111 | trend-decomposition | time_series | data_science | 30,45 | time-series decomposition; STL; autocorrelation; seasonality | ready |
| 112 | yoy-seasonal-comparison | time_series | data_science | 23,37 | seasonal comparison; year-over-year; period comparison | ready |
