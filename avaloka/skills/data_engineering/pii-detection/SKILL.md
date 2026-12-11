---
name: pii-detection
version: '1.0'
status: ready
description: Find the columns that identify a person — by value pattern first, column name second — classify them
  as direct or quasi identifiers, and pseudonymise or generalise them before any analysis reads a row.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 52
- 55
roles:
  required:
  - role: unit_id
    hints:
    - patient_id
    - customer_id
    - record_id
  optional:
  - role: text
    hints:
    - email
    - phone
    - name
    - address
    - notes
  - role: dimension
    hints:
    - postcode
    - gender
  - role: timestamp
    hints:
    - date_of_birth
    - dob
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: scan
  uses: primitive:app.pii.scan_dataframe
  params:
    sample_rows: 200
  lane: online
  after:
  - profile
- id: deidentify
  uses: primitive:app.pii.apply_deidentification
  params:
    strategies:
      direct: pseudonymise
      card: tokenise
      dob: generalise
      postcode: generalise
  lane: online
  after:
  - scan
- id: residual
  uses: sql:residual
  params:
    rule: count of distinct quasi-identifier combinations with one row
  lane: online
  query: |
    -- after de-identification: how many rows are still unique on the remaining quasi-identifier
    SELECT count(*) FILTER (WHERE n = 1) * 1.0 / count(*) AS share_unique_on_quasi_identifiers,
           count(*) AS quasi_identifier_groups
    FROM (SELECT {dimension}, count(*) AS n FROM t GROUP BY 1)
  after:
  - deidentify
checks:
- id: type_from_values
  guard: A column is classified from its values first (email, IPv4, Luhn-valid card, phone) and from its name only
    when the values do not match a pattern; a name hint alone is reported at lower confidence. Numeric dtypes are
    not tested against phone or card patterns, so an amount column is never flagged as a phone number. Values that
    parse as dates are excluded from the phone test, so a date-of-birth column is generalised to an age band, not
    pseudonymised. A free-text column without an identifier pattern is not flagged, and the report says it was scanned
    by sample only.
- id: small_cell_suppression
  guard: Pseudonymisation and tokenisation need a configured key; without one the step refuses rather than falling
    back to an unkeyed hash. Two or more quasi-identifiers together are reported as residual re-identification risk
    with the share of rows unique on their combination.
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
  generator: avaloka.skills.datasets.pii_detection:dataset
  seed: 20261129
  planted_truth:
  - id: direct_columns
    kind: value
    description: 'planted direct_columns = {"email": "email", "phone": "phone", "card_number": "credit_card"}'
  - id: clean_columns
    kind: set
    description: planted clean_columns = ["notes", "visit_count", "charge"]
  public:
  - name: UCI Diabetes 130-US Hospitals
    url: https://archive.ics.uci.edu/dataset/296/diabetes+130-us+hospitals+for+years+1999-2008
    spdx: CC-BY-4.0
    attribution: Clore, J., Cios, K., DeShazo, J. & Strack, B. (2014). Diabetes 130-US Hospitals for Years 1999-2008.
      UCI Machine Learning Repository. doi:10.24432/C5230J
questions:
- Does this patient export contain personal data, and which columns?
- Pseudonymise the customer file so I can still join it to orders.
- After de-identification, can anyone still be singled out?
references:
- data privacy
- de-identification
- k-anonymity
---
## Use when

Before any analysis of data about people: "Is there personal data in this file?",
"Pseudonymise the patients and then analyse visits." Also when a report must show
small groups safely (pair with `small_group_suppression`). Not for finding
duplicate people (use `duplicate_detection`).

## Clarify first

- Whether joins across files must survive (pseudonymise, keyed) or not (redact).
- Whether a PII key is configured for this deployment.
- Which quasi-identifiers the analysis actually needs.

## Method

1. `recipe:profile` for roles.
2. `app.pii.scan_dataframe`: per column, value-pattern tests on a sample, then name
   hints; each finding has a kind, a sensitivity and a recommended strategy.
3. `app.pii.apply_deidentification`: pseudonymise direct identifiers, tokenise card
   numbers keeping the last four, generalise dates of birth and postcodes.
4. SQL: the share of rows unique on the remaining quasi-identifier combination.

## Statistical guards

See `checks`: values before names; numerics skip pattern tests; dates are not
phones; keyed or refused; quasi combinations reported; free text is sampled and not
flagged without a pattern.

## Report

Headline: "<d> direct and <q> quasi identifiers in <cols> columns; <d> pseudonymised
or tokenised, <g> generalised; <share> of rows unique on the remaining quasi set."
Then the findings table (column, kind, confidence, evidence, strategy), the applied
transforms and caveats.
