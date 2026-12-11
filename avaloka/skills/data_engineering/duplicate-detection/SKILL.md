---
name: duplicate-detection
version: '1.0'
status: ready
description: Find exact and near-duplicate records (case, spacing, punctuation and small typos) so counts and joins
  are not inflated, and show every candidate pair for review before anything is dropped.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 24
roles:
  required:
  - role: unit_id
    hints:
    - record_id
    - vendor_id
    - customer_id
    - invoice_id
  - role: text
    hints:
    - name
    - vendor_name
    - customer_name
    - description
  optional:
  - role: measure
    hints:
    - amount
    - total
  - role: dimension
    hints:
    - city
    - postcode
    - country
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: normalise
  uses: sql:normalise
  params:
    key: lower(regexp_replace(name, '[^a-z0-9]', '', 'g'))
  lane: online
  query: "SELECT {unit_id}, {text}, {dimension}, {measure},\n       lower(regexp_replace(CAST({text} AS VARCHAR),\
    \ '[^A-Za-z0-9]', '', 'g')) AS normalised_key\nFROM t\n"
  after:
  - profile
- id: exact
  uses: sql:exact
  params:
    group_by: normalised_key
    having: count(*) > 1
  lane: online
  query: 'SELECT normalised_key, count(*) AS n, list({unit_id} ORDER BY {unit_id}) AS ids

    FROM (SELECT {unit_id}, lower(regexp_replace(CAST({text} AS VARCHAR), ''[^A-Za-z0-9]'', '''', ''g'')) AS normalised_key
    FROM t)

    GROUP BY 1 HAVING count(*) > 1

    '
  after:
  - normalise
- id: near
  uses: primitive:difflib.SequenceMatcher
  params:
    ratio_threshold: 0.9
    block_by: first_letter
  lane: online
  after:
  - exact
checks:
- id: duplicates
  guard: Keys are lower-cased and stripped of whitespace and punctuation before any comparison, so case and spacing
    never count as differences. Equal amounts on different dates are a candidate pair, not a duplicate; the pair
    is listed for review with both dates.
- id: entity_match_precision
  guard: Near-duplicate pairs are formed within blocks (same first letter or same postcode), never across the whole
    table, and the block sizes are reported. The similarity threshold (0.9) is in the report and a pair's ratio
    is shown beside it; pairs under the threshold are not listed. On the planted fixture the method yields at most
    two pairs that were not planted; a higher count is a failed guard, not a tuning matter.
- id: rows_listed_not_deleted
  guard: The skill lists pairs and proposes a survivor; it never deletes rows, and the proposed survivor rule (earliest
    id) is stated.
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
  generator: avaloka.skills.datasets.duplicate_detection:dataset
  seed: 20261129
  planted_truth:
  - id: exact_pairs
    kind: value
    description: planted exact_pairs = 6
  - id: near_pairs
    kind: value
    description: planted near_pairs = 8
  public:
  - name: UCI Online Retail II
    url: https://archive.ics.uci.edu/dataset/502/online+retail+ii
    spdx: CC-BY-4.0
    attribution: Chen, D. (2019). Online Retail II. UCI Machine Learning Repository. doi:10.24432/C5CG6D
questions:
- Which vendors in the master file are the same company spelled differently?
- How many of these 200,000 expense lines are duplicates?
- Are there customers registered twice?
references:
- deduplication
- record linkage
- blocking
---
## Use when

Records that should be one appear more than once: "Are these vendors duplicated?",
"How many expense lines are repeats?", "Why is the customer count higher than
sales says?". Not for matching two different files to each other (use
`entity_resolution`), not for exact duplicate *rows* only (`data_profiling_quality`
already counts those).

## Clarify first

- Which columns identify a record (name alone, or name plus postcode).
- Whether equal amounts on the same day are duplicates or legitimate repeats.
- Which record should survive when a pair is confirmed (earliest, latest, most complete).

## Method

1. `recipe:profile` for the text and id columns.
2. SQL: a normalised key — lower-case, letters and digits only — per record.
3. SQL: exact duplicate groups on the normalised key, `HAVING count(*) > 1`.
4. Near duplicates: within blocks (first letter of the key), `difflib.SequenceMatcher`
   ratio between every pair not already an exact match; keep ratio ≥ 0.9.
5. For every pair, a proposed survivor (earliest id) and the fields that differ.

## Statistical guards

See `checks`: normalise first; block before pairing; the threshold and each ratio
are shown; amounts are evidence only; nothing is deleted; the false-pair bound is a
test, not a tuning knob.

## Report

Headline: "<n_exact> exact and <n_near> near-duplicate pairs among <rows> records
(<share> inflation)." Then the two pair tables with ratios and differing fields, the
inflation figure and caveats (blocks used, threshold).
