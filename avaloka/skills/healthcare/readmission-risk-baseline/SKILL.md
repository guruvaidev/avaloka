---
name: readmission-risk-baseline
version: '1.0'
status: ready
description: Score the risk that a discharged patient returns within 30 days, judged against the prevalence baseline
  with calibration reported and every small subgroup suppressed from the report.
domain: healthcare
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 54
- 56
roles:
  required:
  - role: outcome
    hints:
    - readmitted
    - readmitted_30d
    - returned
    - readmission
  - role: measure
    hints:
    - age
    - prior_admissions
    - length_of_stay
    - n_medications
    - lab_value
  optional:
  - role: dimension
    hints:
    - ward
    - diagnosis
    - discharge_disposition
    - payer
  - role: unit_id
    hints:
    - patient_id
    - encounter_id
  - role: timestamp
    hints:
    - discharge_date
    - admission_date
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: pii
  uses: primitive:app.pii.scan_dataframe
  lane: online
  after:
  - profile
- id: leakage
  uses: primitive:avaloka.stats.detect_target_leakage
  lane: online
  after:
  - pii
- id: baseline
  uses: primitive:sklearn.dummy.DummyClassifier
  params:
    strategy: prior
  lane: online
  after:
  - leakage
- id: train
  uses: primitive:avaloka.modeling.train_candidates
  params:
    task: classification
    test_size: 0.25
  lane: online
  after:
  - baseline
- id: discrimination
  uses: primitive:sklearn.metrics.roc_auc_score
  lane: online
  after:
  - train
- id: suppression
  uses: sql:suppression
  params:
    rule: subgroup rows with n < 11 are withheld
  lane: online
  query: "SELECT {dimension} AS subgroup, count(DISTINCT {unit_id}) AS n,\n       avg(CAST({outcome} AS DOUBLE))\
    \ AS readmission_rate\nFROM t GROUP BY 1 HAVING count(DISTINCT {unit_id}) >= 11 ORDER BY 1\n"
  after:
  - discrimination
checks:
- id: small_cell_suppression
  guard: Direct identifiers are detected and pseudonymised before profiling; names, MRNs and dates of birth never
    reach a feature or a report. Any subgroup (ward, diagnosis, payer) with fewer than 11 patients is withheld from
    every table and chart and the count of suppressed groups is stated.
- id: leakage_safe_split
  guard: Fields recorded after discharge (readmission date, follow-up status) are quarantined before training and
    listed.
- id: baseline_to_beat
  guard: The prior-rate baseline (AUC 0.5, Brier = p(1−p)) is in the headline so the model is seen against doing
    nothing.
- id: calibration
  guard: The Brier score and a ten-bin calibration table accompany AUC; a model with good AUC and poor calibration
    is not called ready for risk stratification.
- id: class_balance
  guard: Metrics come from a stratified holdout of at least 25%; with an encounter-per-patient structure the split
    is grouped by patient.
- id: scope_limit_stated
  guard: The report ranks patients for review and says it is not a clinical decision.
outputs:
- metric
- table
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.readmission_risk_baseline:dataset
  seed: 20261129
  planted_truth:
  - id: prevalence
    kind: value
    description: planted prevalence = 0.12
  - id: baseline_auc
    kind: value
    description: planted baseline_auc = 0.5
  - id: min_model_auc
    kind: value
    description: planted min_model_auc = 0.75
  - id: max_brier
    kind: value
    description: planted max_brier = 0.1
  - id: suppressed_subgroups
    kind: value
    description: planted suppressed_subgroups = 1
  public:
  - name: UCI Diabetes 130-US Hospitals
    url: https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008
    spdx: CC-BY-4.0
    attribution: Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999-2008.
      UCI Machine Learning Repository. doi:10.24432/C5230J
questions:
- Which discharges this week should the care team call first?
- Is a risk model here any better than the base rate?
- Show readmission risk by ward, without exposing small units.
references:
- clinical risk models
- baselines
- supervised classification
- disclosure control
---
## Use when

A hospital or payer asks which discharges are likely to come back within 30 days,
from encounter-level fields known at discharge. The generic method is
`classification_with_baseline`; this skill adds the privacy and calibration rules
clinical data requires. Billing comparisons go to `billing_equivalence`.

## Clarify first

- The outcome definition (30 days, same facility or any, planned readmissions excluded?).
- Which fields are known at discharge; anything later is leakage.
- The smallest subgroup the report may show (default 11, per common small-cell rules).

## Method

1. PII scan and pseudonymisation; profile.
2. Leakage audit; quarantine post-discharge fields.
3. Stratified (or patient-grouped) 75/25 split; prior-rate baseline.
4. The candidate panel; holdout AUC, Brier score, calibration bins.
5. Subgroup tables with small cells withheld.

## Statistical guards

See `checks`: PII first; leakage first; the prevalence baseline in the headline;
calibration beside discrimination; small-cell suppression with the count; stratified
or grouped holdout; the report is a review list, not advice.

## Report

Headline: "<p>% of discharges return within 30 days. The model reaches AUC <auc>
(baseline 0.5) and Brier <b> (baseline <b0>) on <n> held-out encounters; <k> subgroups
withheld (n < 11)." Then the tables and caveats.
