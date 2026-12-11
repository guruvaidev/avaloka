---
name: document-to-table
version: '1.0'
status: planned
description: Turn a pile of documents (invoices, emails, notes) into rows of a declared schema with a provenance
  span per cell, so the extracted figures can be summed, checked and traced back to their source text.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 27
- 92
roles:
  required:
  - role: text
    hints:
    - document_text
    - body
    - content
    - ocr_text
  optional:
  - role: unit_id
    hints:
    - document_id
    - file_name
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: extract
  uses: primitive:semantic.extract_table
  params:
    provenance: span
    batch: 20
  lane: sampled_online
  after:
  - profile
- id: type_check
  uses: primitive:avaloka.stats.profile_column
  lane: online
  after:
  - extract
- id: totals
  uses: sql:totals
  params:
    aggregate: sum
    control_total: declared
  lane: online
  query: "-- extraction coverage before the semantic step: every document should carry an amount line\nSELECT count(*)\
    \ AS documents,\n       count(*) FILTER (WHERE regexp_matches({text}, '(?i)total|amount (payable|due)')) AS\
    \ with_total_line,\n       count(*) FILTER (WHERE {text} IS NULL OR trim({text}) = '') AS blank\nFROM t\n"
  after:
  - type_check
checks:
- id: declared_before_running
  guard: The target columns and their types are declared before extraction; a field the documents do not contain
    is left null, never guessed.
- id: control_total_tie_out
  guard: Every extracted cell carries the character span it came from; a cell with no span is marked unverified
    and excluded from totals. When a known control total exists (a statement total, a count of documents) the extracted
    total is tied out to it before any figure is reported.
- id: type_from_values
  guard: Dates and amounts are parsed with the convention stated (day-month order, thousands separator, currency)
    and rows that fail parsing are listed, not dropped silently.
- id: small_cell_suppression
  guard: Document text goes only to the configured model endpoint; the report quotes spans only when the asker allows
    it.
outputs:
- metric
- table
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
  generator: avaloka.skills.datasets.document_to_table:dataset
  seed: 20261129
  planted_truth:
  - id: rows
    kind: value
    description: planted rows = 60
  - id: columns
    kind: set
    description: planted columns = ["vendor", "date", "total"]
  - id: total_sum
    kind: value
    description: planted total_sum = 183366.27
questions:
- Sum the invoice totals in this folder by vendor and month.
- Make a table of date, counterparty and amount from these confirmation emails.
- Which of these receipts are missing a date or a total?
references:
- data wrangling
- semi-structured spreadsheets
---
## Use when

Figures live in documents, not columns: "Total the invoices in this folder by vendor",
"Pull the dates and amounts out of these emails". Not for a spreadsheet with a header
somewhere other than row 1 (use `header_layout_repair`), not for labelling a short text
column (use `text_column_classification`).

## Clarify first

- The target schema: column names and types.
- Date and number conventions when the documents are from more than one country.
- A control total, if one exists, to tie out against.

## Method

1. `recipe:profile` of the document table (count, length distribution, empties).
2. Declare the schema (names, types, required or optional).
3. `semantic.extract_table` (planned: the semantic_op tier) returns one row per document
   with a provenance span per cell.
4. Type checks per column with `avaloka.stats.profile_column`; parse failures listed.
5. Totals by the grouping asked for, tied to the control total when given.

## Statistical guards

The `checks` list is the contract: schema first; provenance per cell; parsing disclosed;
control total before figures; documents stay in the perimeter.

## Report

Headline: "<n> documents → <n> rows; total <sum> across <k> vendors; <f> cells unverified."
Then the extracted table (with a span link per cell), the tie-out figure, and caveats
(parse failures, unverified cells, conventions used).
