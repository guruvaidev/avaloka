---
name: header-layout-repair
version: '1.0'
status: ready
description: Find the real table inside a spreadsheet canvas (title rows, blank rows, a header that is not row 1,
  subtotal and note rows) and read the units the titles state, so every column has a name and every number a unit
  before analysis.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 27
- 92
- 96
roles:
  required:
  - role: text
    hints:
    - sheet
    - raw
    - column_0
  optional:
  - role: measure
    hints:
    - amount
    - budget
    - actual
    - total
steps:
- id: header_span
  uses: primitive:avaloka.io.detect_header_rows
  params:
    input: the sheet read with header=None
  lane: online
- id: header_row
  uses: primitive:avaloka.io.detect_header_row
  lane: online
  after:
  - header_span
- id: units
  uses: primitive:avaloka.units.stated_units
  params:
    title_rows: rows above the header
  lane: online
  after:
  - header_row
- id: trailer_rows
  uses: sql:trailer_rows
  params:
    statistic: rows whose first cell starts with total/subtotal/note or that are mostly blank, after the header
  lane: online
  query: |
    -- the raw canvas has no row role: row_number() over the read order is the row index
    SELECT row_index
    FROM (SELECT row_number() OVER () - 1 AS row_index, {text} AS label, {measure} AS first_measure FROM t)
    WHERE row_index > $header_row
      AND (regexp_matches(lower(CAST(label AS VARCHAR)), '^(grand )?(sub)?total|^note')
           OR (first_measure IS NULL AND label IS NOT NULL))
  after:
  - units
- id: profile
  uses: recipe:profile
  lane: online
  after:
  - trailer_rows
checks:
- id: type_from_values
  guard: The sheet is read with header=None and no type inference; detection runs on the canvas, never on a frame
    pandas already mis-named. A header row is accepted only when its cells are labels and the row below carries
    values of a different kind; a sheet with no such row is reported as headerless, not given one. Rows whose first
    cell reads total/subtotal/grand total are removed from the data and their count and sum are reported; the sum
    must equal the data sum within rounding or the report says it does not. Trailing rows with one filled cell or
    prose are removed and listed verbatim; they are never data. After repair no column is named Unnamed:<n>; a column
    that still has no label is reported as such and excluded from measures.
- id: unit_consistency
  guard: A currency or scale stated in a title row applies to every numeric column that does not state its own;
    the applied unit and its source row are reported.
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
  generator: avaloka.skills.datasets.header_layout_repair:dataset
  seed: 20261129
  planted_truth:
  - id: header_row
    kind: value
    description: planted header_row = 3
  - id: data_rows
    kind: value
    description: planted data_rows = 12
  - id: subtotal_rows
    kind: set
    description: planted subtotal_rows = [10, 17]
  - id: note_row
    kind: value
    description: planted note_row = 18
  - id: unit
    kind: label
    description: planted unit = "GBP thousands"
questions:
- Read this budget workbook properly; the columns all say Unnamed.
- Which rows in this sheet are subtotals and which are data?
- What unit are these figures in?
references:
- semi-structured spreadsheets
- data wrangling
---
## Use when

A workbook export analysed as-is comes back with `Unnamed: 3` columns, a first row of
blanks or numbers that are a thousand times too small: "The budget workbook with
title rows, notes and subtotals", "Insights across every sheet". Not for files that
are already tidy (profile them directly), not for unit disagreements between two
tidy files (use `measure_disambiguation`).

## Clarify first

- Whether subtotal rows should be removed (the default) or kept as their own table.
- Which sheets are in scope when the workbook has several.
- The unit, when no title states one and the numbers look scaled.

## Method

1. Read the sheet raw (`header=None`).
2. `detect_header_rows` for the header span (one or two rows); the data starts after it.
3. Collect the rows above the header as title rows; `stated_units` for the currency and
   scale they state and the columns they apply to.
4. After the header: remove rows whose first cell reads total/subtotal/grand total and
   trailing one-cell or prose rows; count and list them.
5. Name the columns from the header span; profile the repaired table.

## Statistical guards

See `checks`: raw read; labels-over-values rule; subtotals removed, counted and
reconciled; notes removed and listed; units from titles with their source; no
`Unnamed` column survives silently.

## Report

Headline: "Header on row <r>; <n> data rows; <k> subtotal rows and <m> note rows
removed; amounts in <unit> (row <t>)." Then the layout table, the removed rows,
and caveats (unlabelled columns, subtotal mismatch).
