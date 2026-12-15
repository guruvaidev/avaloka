---
name: churn
version: "1.0"
status: planned
description: Which subscribers are likely to cancel, how soon, and which measured attributes are associated with cancelling
domain: subscription
level: ml
editions: [oss, free, professional, enterprise]
roles:
  required:
    - {role: customer_id}
    - {role: churn_flag}
  optional:
    - {role: tenure}
    - {role: plan}
    - {role: timestamp, hints: [signup_date, start_date]}
    - {role: revenue, hints: [monthly_charges, mrr, arpu]}
    - {role: segment}
    - {role: region}
    - {role: status}
steps:
  - {id: s1, uses: recipe:profile, lane: baseline}
  - {id: s2, uses: recipe:segment, params: {measure: $churn_flag, dimension: $plan}, lane: baseline, after: [s1]}
  - {id: s3, uses: primitive:tabular_classifier, params: {target: $churn_flag, id: $customer_id, exclude: [$status], split: hash_holdout}, lane: model, after: [s1]}
  - {id: s4, uses: primitive:driver_importance, params: {model: s3, top: 8}, lane: drivers, after: [s3]}
  - {id: s5, uses: primitive:survival_curve, params: {duration: $tenure, event: $churn_flag, by: $plan}, lane: survival, after: [s1]}
  - {id: s6, uses: primitive:calibration_check, params: {model: s3, bins: 10}, lane: model, after: [s3]}
checks: [leakage_safe_split, baseline_to_beat, class_balance, calibration, multiple_testing_control, min_rows, causal_wording]
outputs: [table, chart, metric, model, report_section, notebook]
swarm:
  lanes: [baseline, model, drivers, survival]
  min_lanes: 2
  essential: [baseline, model]
  merge: worst_verdict
dataset:
  generator: avaloka.skills.datasets.churn:generate
  seed: 7
  planted_truth:
    - {id: driver_ranking, kind: set, description: "the three planted drivers, support_tickets, month-to-month contract and price increase, in the top four by importance"}
    - {id: churn_rate, kind: value, description: "the planted overall churn rate, 0.21"}
    - {id: leaky_column, kind: label, description: "cancel_reason, which is only set after churn and must be excluded as leakage"}
    - {id: auc_floor, kind: interval, description: "holdout AUC the planted signal supports, between 0.78 and 0.90"}
  public:
    - {name: "Iranian Churn", url: "https://archive.ics.uci.edu/dataset/563", spdx: CC-BY-4.0, attribution: "Iranian Churn [Dataset]. (2020). UCI Machine Learning Repository. doi:10.24432/C5JW3Z"}
questions:
  - "Which customers are likely to churn next month and why?"
  - "What drives cancellations on the month-to-month plan?"
  - "Build a churn model and tell me the top risk factors"
  - "How does retention differ by contract type over tenure?"
  - "Who should we call this week to prevent cancellations?"
references: [Binary classification with imbalanced classes, Leakage and target proxies, Permutation importance, Calibration and Brier score, Survival analysis and Kaplan-Meier]
---
## Use when
The data has one row per subscriber (or can be collapsed to one) and a cancel or churn indicator, and the question is about who will leave, when, or what is associated with leaving.

## Clarify first
Ask which column is the churn indicator when several status-like columns exist. Ask nothing else: a column that is set only after churn (cancel reason, end date) is detected by the leakage gate and excluded with a note, not by asking.

## Method
Profile and a churn-share-by-plan segment give the baseline picture. A classifier (gradient boosting with a logistic baseline, inside a leakage-safe pipeline) is fitted on a deterministic hash holdout; its dummy most-frequent baseline is always reported next to it. Drivers are permutation importances on the holdout, labelled association. The survival lane gives Kaplan-Meier retention by plan over tenure. The model lane also reports calibration so a "likely to churn" list can be read as probabilities.

## Statistical guards
The split is by customer id hash, never random by row, and never uses post-churn columns. The model must beat the most-frequent-class baseline and a random ranking on AUC and precision at k, or the run is qualified (tests/test_below_baseline_is_not_success.py is the precedent). Driver p-values, where shown, are Bonferroni-adjusted across the candidate columns. Every driver sentence is associational; the causal lexicon pins the wording.

## Report
Headline: holdout AUC against the baseline, churn rate, and the top drivers labelled "associated with". Charts: calibration curve, retention by plan, driver bars. Tables: the risk list (id, probability, decile), driver table with direction. Evidence: split method, baseline metrics, excluded leaky columns.
