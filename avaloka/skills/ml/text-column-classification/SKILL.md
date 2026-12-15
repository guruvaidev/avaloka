---
name: text-column-classification
version: '1.0'
status: planned
description: Label a free-text column (tickets, notes, reasons) into a closed set of classes with a confidence per
  row and a measured agreement rate, so the labels can be counted and joined like any other dimension.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 93
- 35
roles:
  required:
  - role: text
    hints:
    - description
    - notes
    - comment
    - subject
    - reason
    - ticket_text
  optional:
  - role: unit_id
    hints:
    - ticket_id
    - row_id
  - role: dimension
    hints:
    - category
    - label
    - class
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: classify
  uses: primitive:semantic.classify_text
  params:
    batch: 50
    confidence: true
  lane: sampled_online
  after:
  - profile
- id: agreement
  uses: sql:agreement
  params:
    holdout: 100
    metric: agreement_with_labelled_rows
  lane: online
  query: '-- the labelled hold-out the semantic step''s predictions are scored against

    SELECT count(*) AS labelled, count(DISTINCT {dimension}) AS classes_present

    FROM (SELECT * FROM t WHERE {dimension} IS NOT NULL ORDER BY hash({unit_id}) LIMIT $holdout)

    '
  after:
  - classify
- id: counts
  uses: sql:counts
  params:
    aggregate: count
    by:
    - class
  lane: online
  query: '-- {dimension} is the class the semantic step assigned

    SELECT {dimension} AS class, count(*) AS rows, count(*) * 1.0 / sum(count(*)) OVER () AS share

    FROM t GROUP BY 1 ORDER BY rows DESC

    '
  after:
  - agreement
checks:
- id: declared_before_running
  guard: The classes are declared (by the asker or by an approved proposal) before any row is labelled; a row that
    fits none is labelled other, never forced into a class.
- id: entity_match_precision
  guard: When a labelled subset exists, agreement on at least one hundred held-out rows is reported with a Wilson
    interval; without labels the report says the counts are unvalidated.
- id: rows_listed_not_deleted
  guard: Rows under the confidence threshold are counted as uncertain and listed for review, not silently assigned
    the top class.
- id: small_cell_suppression
  guard: Text leaves the perimeter only to the configured model endpoint, and verbatims are not quoted in the report
    by default.
- id: missing_share
  guard: Literal N/A, None and empty strings are counted as their own category, not dropped as missing.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - online
  - sampled_online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.text_column_classification:dataset
  seed: 20261129
  planted_truth:
  - id: class_counts
    kind: set
    description: planted class_counts = [300, 250, 200, 150]
  - id: n_classes
    kind: value
    description: planted n_classes = 4
questions:
- Classify the support tickets into billing, login, bug and feature request.
- What share of churn comments are about price?
- Group the free-text 'other' reasons into our five categories.
references:
- text classification
- bag of words
---
## Use when

A column holds short free text and the question needs it as a category: "How many
tickets are about billing versus login?", "Which cancellation reasons are most common?".
Not for discovering themes nobody has named yet (use `free_text_theme_summary`), not
for pulling structured fields out of documents (use `document_to_table`).

## Clarify first

- The class list, when the asker has one; otherwise a proposal of at most twelve classes
  from a sample is shown for approval before labelling.
- Whether a labelled subset exists to measure agreement.
- Whether verbatims may appear in the report (default: no).

## Method

1. `recipe:profile` to find the text column and its empty/N-A share.
2. Fix the class set (declared or approved proposal, plus "other").
3. `semantic.classify_text` (planned: the semantic_op tier) labels rows in batches with a
   confidence; below-threshold rows become "uncertain".
4. Agreement against labelled rows when available; counts per class otherwise flagged
   unvalidated.
5. Counts, shares and the chart; the labels join back by row id.

## Statistical guards

The `checks` list is the contract: closed classes fixed first; agreement measured on a
holdout with an interval; uncertain rows separated; text stays in the perimeter; N/A is
a category.

## Report

Headline: "<n> rows labelled into <k> classes; <top class> is <share>%; agreement with
<m> labelled rows <a>% (<interval>)." Then the class table, the bar chart, and caveats
(uncertain count, unvalidated when no labels, the model used).
