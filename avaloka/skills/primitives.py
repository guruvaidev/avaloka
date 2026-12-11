"""The primitive registry: every ``primitive:<id>`` a SKILL.md step may use.

A primitive is a step that is not one of the ten recipes: a model fit, a
forecaster, a semantic operation over two sources, a ledger check. Each entry
says whether it is implemented (``module`` names the implementation) or still
``planned``. The registry is closed on purpose: an id that is not here is a
parse failure in :mod:`avaloka.skills.schema`, and a ``planned`` id resolves
only for a skill whose ``status`` is ``planned`` (design §1.4). When a
primitive lands, its entry flips to ``implemented`` and every planned skill
that waited on it is re-checked by ``tests/skills/test_catalog.py``.
"""

from __future__ import annotations

from dataclasses import dataclass
from importlib import import_module
from typing import Mapping

STATUSES = ("implemented", "planned")


@dataclass(frozen=True)
class PrimitiveSpec:
    id: str
    title: str
    status: str = "planned"
    module: str | None = None      # "package.module:callable" when implemented

    def __post_init__(self) -> None:
        if self.status not in STATUSES:
            raise ValueError(f"unknown primitive status {self.status!r}")
        if self.status == "implemented" and not self.module:
            raise ValueError(f"implemented primitive {self.id} names no module")

    def resolve(self) -> bool:
        """True when the implementation imports. Planned primitives never resolve."""
        if self.status != "implemented" or not self.module:
            return False
        mod, _, attr = self.module.partition(":")
        try:
            return hasattr(import_module(mod), attr) if attr else bool(import_module(mod))
        except ImportError:
            return False


def _p(id: str, title: str, **kw) -> PrimitiveSpec:
    return PrimitiveSpec(id=id, title=title, **kw)


PRIMITIVES: Mapping[str, PrimitiveSpec] = {p.id: p for p in (
    # anomaly family (design §1.4 "anomaly_iforest")
    _p("isolation_forest", "Isolation forest over numeric features (sklearn)"),
    _p("robust_z", "Robust z-score from median and MAD"),
    _p("seasonal_residual", "Measure less its seasonal median at one coarser grain"),
    _p("contamination_check", "Flagged share against the declared contamination bound"),
    # forecasting family (design §1.4 "demand_forecast")
    _p("naive_seasonal_baseline", "Last-season-same-period baseline that any model must beat"),
    _p("ets_forecast", "Holt-Winters additive ETS with seasonality (statsmodels)"),
    _p("backtest", "Rolling-origin backtest over the last k horizons"),
    _p("stockout_censoring", "Mark demand observations censored by zero stock"),
    _p("reorder_point", "Lead-time demand quantile as the reorder point"),
    # churn / tabular family
    _p("tabular_classifier", "Leakage-safe classifier with a dummy baseline (sklearn)"),
    _p("driver_importance", "Permutation importance with grouped CV, labelled associational"),
    _p("survival_curve", "Kaplan-Meier tenure curve by segment"),
    _p("calibration_check", "Reliability bins and Brier score"),
    # fraud family
    _p("velocity_features", "Per-entity counts and sums in sliding windows"),
    _p("entity_resolution", "Canonical entity ids across sources by exact and normalised keys"),
    _p("rules_engine", "Declared threshold rules over velocity features"),
    _p("graph_components", "Connected components over shared attributes (devices, cards)"),
    _p("fraud_vote", "Union-and-vote merge of fraud lane candidates"),
    # adtech family
    _p("fill_rate", "Filled impressions over requested, by placement and period"),
    _p("bid_density", "Bids per auction and win-rate by price band"),
    _p("floor_price_effect", "Fill and revenue by floor band with a monotonicity check"),
    _p("pacing", "Spend against budget curve by hour and day"),
    # ledger family
    _p("trial_balance", "Debits equal credits per period and per journal"),
    _p("pnl_rollup", "Account-code roll-up to a P&L tree"),
    _p("variance_vs_prior", "Line variance against the prior period and budget"),
    _p("journal_anomalies", "Round amounts, period-end spikes, duplicate journals, odd postings"),
    # data engineering family (breadth catalogue)
    _p("dedupe", "Exact and near-duplicate rows"),
    _p("schema_diff", "Column, type and nullability drift between two snapshots"),
    _p("join_profile", "Cardinality and fan-out of a candidate join"),
    _p("missingness_profile", "Missing share by column and by period"),
    _p("type_coercion", "Numeric and date coercion with an unparsed share"),
    # experiments
    _p("uplift_estimate", "Treatment uplift with confidence interval"),
    # ── v1.1: the breadth catalogue ─────────────────────────────────────────
    # Library and in-tree calls the coder lane may emit today. ``module`` is the import
    # path the registry test resolves; the breadth tests call each through a skill's
    # reference() against its planted truth. Ids are the import path so a reader can
    # look the call up without a second vocabulary.
    _p("avaloka.statistics.compute_statistic", "compute_statistic (avaloka.statistics.core)", status="implemented", module="avaloka.statistics.core:compute_statistic"),
    _p("avaloka.statistics.bootstrap_mean_interval", "bootstrap_mean_interval (avaloka.statistics.core)", status="implemented", module="avaloka.statistics.core:bootstrap_mean_interval"),
    _p("avaloka.statistics.analytic_mean_interval", "analytic_mean_interval (avaloka.statistics.core)", status="implemented", module="avaloka.statistics.core:analytic_mean_interval"),
    _p("avaloka.uncertainty.split_conformal_regression", "split_conformal_regression (avaloka.uncertainty.conformal)", status="implemented", module="avaloka.uncertainty.conformal:split_conformal_regression"),
    _p("avaloka.uncertainty.split_conformal_classification", "split_conformal_classification (avaloka.uncertainty.conformal)", status="implemented", module="avaloka.uncertainty.conformal:split_conformal_classification"),
    _p("avaloka.stats.profile_column", "profile_column (avaloka.stats)", status="implemented", module="avaloka.stats:profile_column"),
    _p("avaloka.stats.quality_report", "quality_report (avaloka.stats)", status="implemented", module="avaloka.stats:quality_report"),
    _p("avaloka.stats.detect_target_leakage", "detect_target_leakage (avaloka.stats)", status="implemented", module="avaloka.stats:detect_target_leakage"),
    _p("avaloka.stats.correlation_pairs", "correlation_pairs (avaloka.stats)", status="implemented", module="avaloka.stats:correlation_pairs"),
    _p("avaloka.stats.infer_role", "infer_role (avaloka.stats)", status="implemented", module="avaloka.stats:infer_role"),
    _p("avaloka.modeling.train_candidates", "train_candidates (avaloka.modeling)", status="implemented", module="avaloka.modeling:train_candidates"),
    _p("avaloka.modeling.classification_detail", "classification_detail (avaloka.modeling)", status="implemented", module="avaloka.modeling:classification_detail"),
    _p("avaloka.units.read_unit", "read_unit (avaloka.units)", status="implemented", module="avaloka.units:read_unit"),
    _p("avaloka.units.stated_units", "stated_units (avaloka.units)", status="implemented", module="avaloka.units:stated_units"),
    _p("avaloka.swarm_sizing.size_fleet", "size_fleet (avaloka.swarm_sizing)", status="implemented", module="avaloka.swarm_sizing:size_fleet"),
    _p("app.pii.scan_dataframe", "scan_dataframe (app.agents.pii_agent)", status="implemented", module="app.agents.pii_agent:scan_dataframe"),
    _p("app.pii.apply_deidentification", "apply_deidentification (app.agents.pii_agent)", status="implemented", module="app.agents.pii_agent:apply_deidentification"),
    _p("avaloka.io.detect_header_row", "detect_header_row (avaloka.io.table_shape)", status="implemented", module="avaloka.io.table_shape:detect_header_row"),
    _p("avaloka.io.detect_header_rows", "detect_header_rows (avaloka.io.table_shape)", status="implemented", module="avaloka.io.table_shape:detect_header_rows"),
    _p("scipy.stats.ttest_ind", "ttest_ind (scipy.stats)", status="implemented", module="scipy.stats:ttest_ind"),
    _p("scipy.stats.ttest_rel", "ttest_rel (scipy.stats)", status="implemented", module="scipy.stats:ttest_rel"),
    _p("scipy.stats.mannwhitneyu", "mannwhitneyu (scipy.stats)", status="implemented", module="scipy.stats:mannwhitneyu"),
    _p("scipy.stats.wilcoxon", "wilcoxon (scipy.stats)", status="implemented", module="scipy.stats:wilcoxon"),
    _p("scipy.stats.f_oneway", "f_oneway (scipy.stats)", status="implemented", module="scipy.stats:f_oneway"),
    _p("scipy.stats.kruskal", "kruskal (scipy.stats)", status="implemented", module="scipy.stats:kruskal"),
    _p("scipy.stats.chi2_contingency", "chi2_contingency (scipy.stats)", status="implemented", module="scipy.stats:chi2_contingency"),
    _p("scipy.stats.fisher_exact", "fisher_exact (scipy.stats)", status="implemented", module="scipy.stats:fisher_exact"),
    _p("scipy.stats.shapiro", "shapiro (scipy.stats)", status="implemented", module="scipy.stats:shapiro"),
    _p("scipy.stats.normaltest", "normaltest (scipy.stats)", status="implemented", module="scipy.stats:normaltest"),
    _p("scipy.stats.levene", "levene (scipy.stats)", status="implemented", module="scipy.stats:levene"),
    _p("scipy.stats.ks_2samp", "ks_2samp (scipy.stats)", status="implemented", module="scipy.stats:ks_2samp"),
    _p("scipy.stats.bootstrap", "bootstrap (scipy.stats)", status="implemented", module="scipy.stats:bootstrap"),
    _p("scipy.stats.pearsonr", "pearsonr (scipy.stats)", status="implemented", module="scipy.stats:pearsonr"),
    _p("scipy.stats.spearmanr", "spearmanr (scipy.stats)", status="implemented", module="scipy.stats:spearmanr"),
    _p("scipy.stats.skew", "skew (scipy.stats)", status="implemented", module="scipy.stats:skew"),
    _p("scipy.stats.kurtosis", "kurtosis (scipy.stats)", status="implemented", module="scipy.stats:kurtosis"),
    _p("scipy.stats.median_abs_deviation", "median_abs_deviation (scipy.stats)", status="implemented", module="scipy.stats:median_abs_deviation"),
    _p("scipy.stats.binomtest", "binomtest (scipy.stats)", status="implemented", module="scipy.stats:binomtest"),
    _p("scipy.stats.poisson", "poisson (scipy.stats)", status="implemented", module="scipy.stats:poisson"),
    _p("scipy.stats.norm", "norm (scipy.stats)", status="implemented", module="scipy.stats:norm"),
    _p("scipy.signal.periodogram", "periodogram (scipy.signal)", status="implemented", module="scipy.signal:periodogram"),
    _p("scipy.optimize.minimize", "minimize (scipy.optimize)", status="implemented", module="scipy.optimize:minimize"),
    _p("statsmodels.OLS", "OLS (statsmodels.api)", status="implemented", module="statsmodels.api:OLS"),
    _p("statsmodels.WLS", "WLS (statsmodels.api)", status="implemented", module="statsmodels.api:WLS"),
    _p("statsmodels.Logit", "Logit (statsmodels.api)", status="implemented", module="statsmodels.api:Logit"),
    _p("statsmodels.GLM", "GLM (statsmodels.api)", status="implemented", module="statsmodels.api:GLM"),
    _p("statsmodels.families.Poisson", "Poisson (statsmodels.genmod.families)", status="implemented", module="statsmodels.genmod.families:Poisson"),
    _p("statsmodels.families.Gamma", "Gamma (statsmodels.genmod.families)", status="implemented", module="statsmodels.genmod.families:Gamma"),
    _p("statsmodels.families.NegativeBinomial", "NegativeBinomial (statsmodels.genmod.families)", status="implemented", module="statsmodels.genmod.families:NegativeBinomial"),
    _p("statsmodels.IV2SLS", "IV2SLS (statsmodels.sandbox.regression.gmm)", status="implemented", module="statsmodels.sandbox.regression.gmm:IV2SLS"),
    _p("statsmodels.stats.multitest.multipletests", "multipletests (statsmodels.stats.multitest)", status="implemented", module="statsmodels.stats.multitest:multipletests"),
    _p("statsmodels.stats.power.TTestIndPower", "TTestIndPower (statsmodels.stats.power)", status="implemented", module="statsmodels.stats.power:TTestIndPower"),
    _p("statsmodels.stats.power.NormalIndPower", "NormalIndPower (statsmodels.stats.power)", status="implemented", module="statsmodels.stats.power:NormalIndPower"),
    _p("statsmodels.stats.proportion.proportions_ztest", "proportions_ztest (statsmodels.stats.proportion)", status="implemented", module="statsmodels.stats.proportion:proportions_ztest"),
    _p("statsmodels.stats.proportion.proportion_confint", "proportion_confint (statsmodels.stats.proportion)", status="implemented", module="statsmodels.stats.proportion:proportion_confint"),
    _p("statsmodels.stats.proportion.proportions_chisquare", "proportions_chisquare (statsmodels.stats.proportion)", status="implemented", module="statsmodels.stats.proportion:proportions_chisquare"),
    _p("statsmodels.stats.weightstats.ttost_ind", "ttost_ind (statsmodels.stats.weightstats)", status="implemented", module="statsmodels.stats.weightstats:ttost_ind"),
    _p("statsmodels.stats.weightstats.DescrStatsW", "DescrStatsW (statsmodels.stats.weightstats)", status="implemented", module="statsmodels.stats.weightstats:DescrStatsW"),
    _p("statsmodels.stats.multicomp.pairwise_tukeyhsd", "pairwise_tukeyhsd (statsmodels.stats.multicomp)", status="implemented", module="statsmodels.stats.multicomp:pairwise_tukeyhsd"),
    _p("statsmodels.stats.outliers_influence.variance_inflation_factor", "variance_inflation_factor (statsmodels.stats.outliers_influence)", status="implemented", module="statsmodels.stats.outliers_influence:variance_inflation_factor"),
    _p("statsmodels.stats.diagnostic.het_breuschpagan", "het_breuschpagan (statsmodels.stats.diagnostic)", status="implemented", module="statsmodels.stats.diagnostic:het_breuschpagan"),
    _p("statsmodels.stats.stattools.durbin_watson", "durbin_watson (statsmodels.stats.stattools)", status="implemented", module="statsmodels.stats.stattools:durbin_watson"),
    _p("statsmodels.stats.stattools.jarque_bera", "jarque_bera (statsmodels.stats.stattools)", status="implemented", module="statsmodels.stats.stattools:jarque_bera"),
    _p("statsmodels.tsa.seasonal.STL", "STL (statsmodels.tsa.seasonal)", status="implemented", module="statsmodels.tsa.seasonal:STL"),
    _p("statsmodels.tsa.seasonal.seasonal_decompose", "seasonal_decompose (statsmodels.tsa.seasonal)", status="implemented", module="statsmodels.tsa.seasonal:seasonal_decompose"),
    _p("statsmodels.tsa.holtwinters.ExponentialSmoothing", "ExponentialSmoothing (statsmodels.tsa.holtwinters)", status="implemented", module="statsmodels.tsa.holtwinters:ExponentialSmoothing"),
    _p("statsmodels.tsa.arima.ARIMA", "ARIMA (statsmodels.tsa.arima.model)", status="implemented", module="statsmodels.tsa.arima.model:ARIMA"),
    _p("statsmodels.tsa.stattools.acf", "acf (statsmodels.tsa.stattools)", status="implemented", module="statsmodels.tsa.stattools:acf"),
    _p("statsmodels.tsa.stattools.adfuller", "adfuller (statsmodels.tsa.stattools)", status="implemented", module="statsmodels.tsa.stattools:adfuller"),
    _p("statsmodels.tsa.stattools.kpss", "kpss (statsmodels.tsa.stattools)", status="implemented", module="statsmodels.tsa.stattools:kpss"),
    _p("sklearn.linear_model.LogisticRegression", "LogisticRegression (sklearn.linear_model)", status="implemented", module="sklearn.linear_model:LogisticRegression"),
    _p("sklearn.linear_model.LinearRegression", "LinearRegression (sklearn.linear_model)", status="implemented", module="sklearn.linear_model:LinearRegression"),
    _p("sklearn.linear_model.Ridge", "Ridge (sklearn.linear_model)", status="implemented", module="sklearn.linear_model:Ridge"),
    _p("sklearn.ensemble.HistGradientBoostingClassifier", "HistGradientBoostingClassifier (sklearn.ensemble)", status="implemented", module="sklearn.ensemble:HistGradientBoostingClassifier"),
    _p("sklearn.ensemble.HistGradientBoostingRegressor", "HistGradientBoostingRegressor (sklearn.ensemble)", status="implemented", module="sklearn.ensemble:HistGradientBoostingRegressor"),
    _p("sklearn.ensemble.RandomForestClassifier", "RandomForestClassifier (sklearn.ensemble)", status="implemented", module="sklearn.ensemble:RandomForestClassifier"),
    _p("sklearn.ensemble.IsolationForest", "IsolationForest (sklearn.ensemble)", status="implemented", module="sklearn.ensemble:IsolationForest"),
    _p("sklearn.cluster.KMeans", "KMeans (sklearn.cluster)", status="implemented", module="sklearn.cluster:KMeans"),
    _p("sklearn.mixture.GaussianMixture", "GaussianMixture (sklearn.mixture)", status="implemented", module="sklearn.mixture:GaussianMixture"),
    _p("sklearn.decomposition.PCA", "PCA (sklearn.decomposition)", status="implemented", module="sklearn.decomposition:PCA"),
    _p("sklearn.preprocessing.StandardScaler", "StandardScaler (sklearn.preprocessing)", status="implemented", module="sklearn.preprocessing:StandardScaler"),
    _p("sklearn.metrics.silhouette_score", "silhouette_score (sklearn.metrics)", status="implemented", module="sklearn.metrics:silhouette_score"),
    _p("sklearn.metrics.roc_auc_score", "roc_auc_score (sklearn.metrics)", status="implemented", module="sklearn.metrics:roc_auc_score"),
    _p("sklearn.metrics.f1_score", "f1_score (sklearn.metrics)", status="implemented", module="sklearn.metrics:f1_score"),
    _p("sklearn.metrics.confusion_matrix", "confusion_matrix (sklearn.metrics)", status="implemented", module="sklearn.metrics:confusion_matrix"),
    _p("sklearn.metrics.mean_absolute_error", "mean_absolute_error (sklearn.metrics)", status="implemented", module="sklearn.metrics:mean_absolute_error"),
    _p("sklearn.model_selection.cross_val_score", "cross_val_score (sklearn.model_selection)", status="implemented", module="sklearn.model_selection:cross_val_score"),
    _p("sklearn.model_selection.StratifiedKFold", "StratifiedKFold (sklearn.model_selection)", status="implemented", module="sklearn.model_selection:StratifiedKFold"),
    _p("sklearn.model_selection.GroupKFold", "GroupKFold (sklearn.model_selection)", status="implemented", module="sklearn.model_selection:GroupKFold"),
    _p("sklearn.model_selection.TimeSeriesSplit", "TimeSeriesSplit (sklearn.model_selection)", status="implemented", module="sklearn.model_selection:TimeSeriesSplit"),
    _p("sklearn.inspection.permutation_importance", "permutation_importance (sklearn.inspection)", status="implemented", module="sklearn.inspection:permutation_importance"),
    _p("sklearn.inspection.partial_dependence", "partial_dependence (sklearn.inspection)", status="implemented", module="sklearn.inspection:partial_dependence"),
    _p("sklearn.neighbors.NearestNeighbors", "NearestNeighbors (sklearn.neighbors)", status="implemented", module="sklearn.neighbors:NearestNeighbors"),
    _p("sklearn.dummy.DummyClassifier", "DummyClassifier (sklearn.dummy)", status="implemented", module="sklearn.dummy:DummyClassifier"),
    _p("sklearn.dummy.DummyRegressor", "DummyRegressor (sklearn.dummy)", status="implemented", module="sklearn.dummy:DummyRegressor"),
    _p("difflib.SequenceMatcher", "SequenceMatcher (difflib)", status="implemented", module="difflib:SequenceMatcher"),
    _p("pandas.merge_asof", "merge_asof (pandas)", status="implemented", module="pandas:merge_asof"),
    _p("pandas.crosstab", "crosstab (pandas)", status="implemented", module="pandas:crosstab"),
    _p("pandas.qcut", "qcut (pandas)", status="implemented", module="pandas:qcut"),
    _p("numpy.polyfit", "polyfit (numpy)", status="implemented", module="numpy:polyfit"),
    _p("numpy.percentile", "percentile (numpy)", status="implemented", module="numpy:percentile"),
    # planned primitives the breadth skills wait on (docs/skills/BACKLOG.md)
    _p("schema.embedding_match", "Column-to-column matching across files from name and sample-value embeddings, with a confidence per pair"),
    _p("storage.partition_stats", "File count, size distribution, partition keys and small-file ratio of an object-store prefix, without reading rows"),
    _p("causal.synthetic_control", "Donor-pool weights by constrained least squares, pre-period fit and in-space placebo distribution"),
    _p("text.embed", "Local sentence embeddings for short free text that never leave the perimeter"),
    _p("mmm.adstock_saturation", "Geometric adstock and Hill saturation fitted jointly with the media regression; a response curve per channel"),
    _p("clv.bg_nbd", "BG/NBD + Gamma-Gamma probabilistic lifetime value with a calibration/holdout split"),
    _p("explain.shap", "SHAP values for tree and linear models, local and global, in the bounded coder lane"),
    _p("ts.changepoint_pelt", "Penalised exact linear-time changepoint search (PELT) for mean and variance shifts, penalty by BIC"),
    _p("semantic.classify_text", "Label a free-text column into a closed class set by batched model calls, with a confidence per row and held-out agreement"),
    _p("semantic.extract_table", "Rows of a declared schema from documents (PDF, email, notes) with a provenance span per cell"),
    _p("semantic.summarise_themes", "Themes in short free text with counts; representative quotes withheld by default for privacy"),
    _p("compute.cost_model", "Rows scanned, bytes read, lane and wall-clock estimated from the profile and plan before a run, reconciled after"),
)}

PRIMITIVE_IDS: tuple[str, ...] = tuple(PRIMITIVES)


def get(primitive_id: str) -> PrimitiveSpec:
    try:
        return PRIMITIVES[primitive_id]
    except KeyError:
        raise KeyError(f"unknown primitive {primitive_id!r}; allowed: {PRIMITIVE_IDS}") from None
