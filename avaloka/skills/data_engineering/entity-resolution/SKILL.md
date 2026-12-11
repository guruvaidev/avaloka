---
name: entity-resolution
version: '1.0'
status: planned
description: Match the same real-world entity (supplier, customer, product) across two or more files whose names,
  codes and addresses are spelled differently, with a reviewable confidence per match.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 34
- 47
roles:
  required:
  - role: unit_id
    hints:
    - supplier_id
    - vendor_code
    - customer_id
  - role: text
    hints:
    - name
    - supplier_name
    - legal_name
    - address
    - street
    many: true
  optional:
  - role: dimension
    hints:
    - postcode
    - city
    - country
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: normalise
  uses: sql:normalise
  params:
    key: lower(regexp_replace(name, '[^a-z0-9 ]', '', 'g'))
    drop_tokens:
    - ltd
    - limited
    - inc
    - plc
    - gmbh
  lane: online
  query: |
    SELECT file, {unit_id}, {dimension},
           trim(regexp_replace(regexp_replace(lower(CAST({text} AS VARCHAR)), '[^a-z0-9 ]', '', 'g'),
                               '\b(ltd|limited|inc|plc|gmbh|llc|co)\b', '', 'g')) AS name_key
    FROM t
  after:
  - profile
- id: block
  uses: primitive:entity_resolution
  params:
    keys:
    - postcode
    - first_token
  lane: online
  after:
  - normalise
- id: cluster
  uses: sql:cluster
  params:
    rule: connected components over accepted pairs
  lane: online
  query: |
    -- until match.blocking / fuzzy scoring ship, accepted pairs are exact matches on the normalised name
    -- across files; connected components over them give one entity id per record
    WITH accepted_pairs AS (
      SELECT a.{unit_id} AS left_id, b.{unit_id} AS right_id
      FROM normalise a JOIN normalise b ON a.name_key = b.name_key AND a.file < b.file),
    comp AS (
      SELECT left_id AS entity_id, right_id AS member FROM accepted_pairs
      UNION ALL SELECT left_id, left_id FROM accepted_pairs)
    SELECT min(entity_id) AS entity_id, member AS {unit_id} FROM comp GROUP BY member
  after:
  - block
checks:
- id: entity_match_precision
  guard: Ltd, Limited, Inc, PLC and GmbH are dropped from the key before scoring so a suffix never decides a match.
    Pairs are scored only within blocks and the largest block size is in the report; a block over 500 records is
    split on a second key. Pairs at or above 0.85 are proposed matches; pairs between 0.7 and 0.85 are listed for
    human review; below 0.7 is not shown. When one record in file A matches several in file B, the best is proposed
    and the rest are listed as conflicts, never merged. When a labelled sample of known matches exists, precision
    and recall at the threshold are reported before the mapping is applied.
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
  generator: avaloka.skills.datasets.entity_resolution:dataset
  seed: 20261129
  planted_truth:
  - id: true_matches
    kind: value
    description: planted true_matches = 120
  - id: file_a_rows
    kind: value
    description: planted file_a_rows = 150
  - id: file_b_rows
    kind: value
    description: planted file_b_rows = 140
questions:
- Which suppliers appear in both the 2025 and 2026 vendor files?
- Match these three regional customer lists into one.
- Which product names in the two catalogues are the same item?
references:
- record linkage
- blocking
- data integration
---
## Use when

Two or more files describe the same suppliers, customers or products with no shared
key: "Which of these three suppliers' inventory files are the same vendor?", "Merge
the regional customer lists." Not for repeats within one file (use
`duplicate_detection`), not for matching column names across files (use
`schema_mapping`).

## Clarify first

- Which fields identify an entity, and their relative weight.
- Whether a labelled sample of known matches exists for calibration.
- What happens to conflicts: review list or best-match only.

## Method

1. `recipe:profile` both files.
2. Normalise names (case, punctuation, legal suffixes) in SQL.
3. Block on postcode and the first name token (`match.blocking`, planned).
4. Score pairs within blocks with weighted field similarities (`match.fuzzy_score`,
   planned); accept ≥ 0.85, review 0.7–0.85.
5. Connected components over accepted pairs give the entity clusters.

## Statistical guards

See `checks`: suffixes out; blocks bounded and reported; a review band, not a
single cut; one-to-one preferred with conflicts listed; precision and recall on a
labelled sample before applying.

## Report

Headline: "<n> proposed matches between <a> and <b> records (<share> of A); <m>
pairs for review." Then the three tables and caveats (block sizes, threshold,
calibration sample if any).
