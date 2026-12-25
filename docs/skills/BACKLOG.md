# Planned primitives (developer backlog)

Rendered from `avaloka.skills.primitives` (status `planned`) by
`python -m avaloka.skills.catalog --write`. A skill whose steps name one of these is
`status: planned`; when the primitive lands, flip its status to `implemented` with its
import path, add the skill's `reference()` / `check()` and golden, and flip the skill.

| primitive | what it must do | skills waiting |
|---|---|---|
| `isolation_forest` | Isolation forest over numeric features (sklearn) | finance/fraud, general/anomaly-iforest |
| `robust_z` | Robust z-score from median and MAD | general/anomaly-iforest |
| `seasonal_residual` | Measure less its seasonal median at one coarser grain | general/anomaly-iforest |
| `contamination_check` | Flagged share against the declared contamination bound | general/anomaly-iforest |
| `naive_seasonal_baseline` | Last-season-same-period baseline that any model must beat | supply_chain/demand-forecast |
| `ets_forecast` | Holt-Winters additive ETS with seasonality (statsmodels) | supply_chain/demand-forecast |
| `backtest` | Rolling-origin backtest over the last k horizons | supply_chain/demand-forecast |
| `stockout_censoring` | Mark demand observations censored by zero stock | supply_chain/demand-forecast |
| `reorder_point` | Lead-time demand quantile as the reorder point | supply_chain/demand-forecast |
| `tabular_classifier` | Leakage-safe classifier with a dummy baseline (sklearn) | subscription/churn |
| `driver_importance` | Permutation importance with grouped CV, labelled associational | subscription/churn |
| `survival_curve` | Kaplan-Meier tenure curve by segment | subscription/churn |
| `calibration_check` | Reliability bins and Brier score | subscription/churn |
| `velocity_features` | Per-entity counts and sums in sliding windows | finance/fraud |
| `entity_resolution` | Canonical entity ids across sources by exact and normalised keys | data_engineering/entity-resolution, finance/fraud |
| `rules_engine` | Declared threshold rules over velocity features | finance/fraud |
| `graph_components` | Connected components over shared attributes (devices, cards) | finance/fraud |
| `fraud_vote` | Union-and-vote merge of fraud lane candidates | finance/fraud |
| `fill_rate` | Filled impressions over requested, by placement and period | adtech/adtech-supply-demand |
| `bid_density` | Bids per auction and win-rate by price band | adtech/adtech-supply-demand |
| `floor_price_effect` | Fill and revenue by floor band with a monotonicity check | adtech/adtech-supply-demand, adtech/bid-landscape-floor |
| `pacing` | Spend against budget curve by hour and day | adtech/adtech-supply-demand |
| `trial_balance` | Debits equal credits per period and per journal | finance/pnl-ledger |
| `pnl_rollup` | Account-code roll-up to a P&L tree | finance/pnl-ledger |
| `variance_vs_prior` | Line variance against the prior period and budget | finance/pnl-ledger |
| `journal_anomalies` | Round amounts, period-end spikes, duplicate journals, odd postings | finance/pnl-ledger |
| `dedupe` | Exact and near-duplicate rows | — |
| `schema_diff` | Column, type and nullability drift between two snapshots | — |
| `join_profile` | Cardinality and fan-out of a candidate join | — |
| `missingness_profile` | Missing share by column and by period | — |
| `type_coercion` | Numeric and date coercion with an unparsed share | — |
| `uplift_estimate` | Treatment uplift with confidence interval | econometrics/heterogeneous-effects |
| `schema.embedding_match` | Column-to-column matching across files from name and sample-value embeddings, with a confidence per pair | data_engineering/schema-mapping |
| `storage.partition_stats` | File count, size distribution, partition keys and small-file ratio of an object-store prefix, without reading rows | data_engineering/job-cost-estimate, data_engineering/partition-cost-estimate |
| `causal.synthetic_control` | Donor-pool weights by constrained least squares, pre-period fit and in-space placebo distribution | econometrics/synthetic-control |
| `text.embed` | Local sentence embeddings for short free text that never leave the perimeter | ml/text-classification-baseline |
| `mmm.adstock_saturation` | Geometric adstock and Hill saturation fitted jointly with the media regression; a response curve per channel | marketing/marketing-mix-model |
| `clv.bg_nbd` | BG/NBD + Gamma-Gamma probabilistic lifetime value with a calibration/holdout split | — |
| `explain.shap` | SHAP values for tree and linear models, local and global, in the bounded coder lane | — |
| `ts.changepoint_pelt` | Penalised exact linear-time changepoint search (PELT) for mean and variance shifts, penalty by BIC | — |
| `semantic.classify_text` | Label a free-text column into a closed class set by batched model calls, with a confidence per row and held-out agreement | ml/text-column-classification |
| `semantic.extract_table` | Rows of a declared schema from documents (PDF, email, notes) with a provenance span per cell | ml/document-to-table |
| `semantic.summarise_themes` | Themes in short free text with counts; representative quotes withheld by default for privacy | ml/free-text-theme-summary |
| `compute.cost_model` | Rows scanned, bytes read, lane and wall-clock estimated from the profile and plan before a run, reconciled after | data_engineering/job-cost-estimate, data_engineering/large-scale-aggregation-plan |
