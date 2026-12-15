---
name: model-family-comparison
version: '1.0'
status: ready
description: Compare linear, forest and boosting families on identical folds and pick the simplest family whose
  score is within fold noise of the best, so a complex model has to earn its place.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 80
- 13
roles:
  required:
  - role: outcome
    hints:
    - renewed
    - churned
    - defaulted
    - revenue
    - units
  - role: measure
    hints:
    - tenure
    - usage
    - spend
    - price
  optional:
  - role: dimension
    hints:
    - segment
    - region
    - plan
  - role: unit_id
    hints:
    - customer_id
  - role: timestamp
    hints:
    - date
    - month
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: folds
  uses: primitive:sklearn.model_selection.StratifiedKFold
  params:
    n_splits: 5
    shuffle: true
    shared: true
  lane: online
  after:
  - profile
- id: panel
  uses: primitive:avaloka.modeling.train_candidates
  params:
    algorithms:
    - linear
    - random_forest
    - gradient_boosting
    ensemble: true
  lane: online
  after:
  - folds
- id: scores
  uses: primitive:sklearn.model_selection.cross_val_score
  lane: online
  after:
  - panel
checks:
- id: grouped_cv
  guard: Every family is scored on the same fold assignments (from validation_design); a comparison across different
    splits is refused. Each family reports its cross-validated mean and standard deviation; the headline never quotes
    a mean alone.
- id: declared_before_running
  guard: The winner is the simplest family (linear, then forest, then boosting) whose mean is within one standard
    deviation of the best mean; the rule is printed with the numbers.
- id: robustness_cross_check
  guard: An ensemble is chosen only when its interval lies wholly beyond the best single family (avaloka.modeling.ensemble_verdict);
    otherwise the single is kept as cheaper to serve and explain.
- id: baseline_to_beat
  guard: The trivial baseline appears in the same table so "best family" is also seen against "no model".
- id: temporal_holdout
  guard: The chosen family is scored once on the untouched holdout and that figure is the one reported for deployment.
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
  generator: avaloka.skills.datasets.model_family_comparison:dataset
  seed: 20261129
  planted_truth:
  - id: winner
    kind: label
    description: planted winner = "linear"
  - id: rule
    kind: label
    description: planted rule = "within_one_std_simplest"
  public:
  - name: UCI Adult
    url: https://archive.ics.uci.edu/dataset/2/adult
    spdx: CC-BY-4.0
    attribution: Becker, B. & Kohavi, R. (1996). Adult. UCI Machine Learning Repository. doi:10.24432/C5XW20
questions:
- Do we need gradient boosting here, or is logistic regression as good?
- Compare model families on the churn data and tell me what the differences mean.
- Is the ensemble actually better, or just more expensive?
references:
- model selection
- bias-variance
- cross-validation
- baselines
---
## Use when

"Which kind of model should we use?" or "is the boosted model worth it?". Runs after
`validation_design` has fixed the folds and before deployment. The deep skills call it
with their own feature sets; this skill is the generic rule.

## Clarify first

- The metric that matters (AUC, macro-F1, MAE) and its direction.
- Serving constraints that favour a simpler family (latency, explainability, cost).
- Whether an ensemble is acceptable to operate.

## Method

1. Profile; fold assignments from the validation design.
2. Linear, random forest and gradient boosting on identical folds; mean ± std each.
3. The parsimony rule: simplest family within one standard deviation of the best.
4. Ensemble verdict against the best single; holdout score of the choice.

## Statistical guards

See `checks`: same folds; mean and spread; the parsimony rule printed; the ensemble
must earn it; the baseline in the table; a single holdout confirmation.

## Report

Headline: "Linear, forest and boosting score AUC <a> ± <s>, <b> ± <t>, <c> ± <u> on
the same five folds; the differences are inside fold noise, so the linear model is
chosen." The family table, the interval chart, and caveats.
