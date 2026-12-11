---
name: measure-disambiguation
version: '1.0'
status: ready
description: When a question's word ("revenue") matches more than one column, find the candidates, their units and
  whether one is derivable from another, and ask the user only when the candidates would give different answers.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 40
- 72
roles:
  required:
  - role: measure
    hints:
    - revenue
    - gross_revenue
    - net_revenue
    - sales
    - amount
  optional:
  - role: text
    hints:
    - title
    - sheet_title
    - notes
steps:
- id: roles
  uses: primitive:avaloka.stats.infer_role
  lane: online
- id: units
  uses: primitive:avaloka.units.read_unit
  params:
    from: column names and title rows
  lane: online
  after:
  - roles
- id: derivable
  uses: sql:derivable
  params:
    rule: a = b - c or a = b * (1 - d) within 0.5% on 99% of rows
  lane: online
  query: 'SELECT count(*) FILTER (WHERE abs(net_revenue - (gross_revenue - discount)) <= 0.005 * abs({measure}))
    * 1.0 / count(*) AS share_within_half_pct

    FROM t

    '
  after:
  - units
checks:
- id: type_from_values
  guard: A candidate must be a numeric measure by role; a column named like the word but holding ranks, percentages
    or ids is listed as excluded with the reason.
- id: unit_consistency
  guard: Columns are compared only after each is brought to a common unit from its name or title (thousands, currency);
    columns whose unit cannot be read are flagged, not assumed.
- id: control_total_tie_out
  guard: Two candidates are reconcilable when one equals an arithmetic combination of the others within 0.5% on
    at least 99% of rows; the derivation is shown. A total is never computed by summing candidates; if the question
    needs a column that does not exist, the answer is limited and names the nearest candidates.
- id: declared_before_running
  guard: The verdict is ask when at least two candidates are not derivable from one another and the question does
    not name one; a single candidate, or derivable ones, proceed with the choice stated.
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
  generator: avaloka.skills.datasets.measure_disambiguation:dataset
  seed: 20261129
  planted_truth:
  - id: word
    kind: label
    description: planted word = "revenue"
  - id: candidates
    kind: set
    description: planted candidates = ["gross_revenue", "net_revenue"]
  - id: derivable
    kind: value
    description: 'planted derivable = {"net_revenue": "gross_revenue - discount"}'
  - id: excluded
    kind: set
    description: planted excluded = ["revenue_rank"]
  - id: verdict
    kind: label
    description: planted verdict = "ask"
questions:
- What's our revenue by region?
- Total revenue by quarter.
- '"Average sales per store" over `sales_units` and `sales_value`.'
references:
- semantic layer
- metric definitions
---
## Use when

The question uses a business word and the data has several columns that could be it:
"What's our revenue by region?" over `gross_revenue` and `net_revenue`; "Total revenue
by quarter" when no column is a total. Not for unit repair inside one spreadsheet
(use `header_layout_repair`), not for picking a target to model (that is the
training agent's leakage audit, `leakage_audit`).

## Clarify first

Nothing before running: this skill decides whether to ask. When it asks, the question
names the candidates, their units and whether they reconcile.

## Method

1. Role every column; keep numeric measures.
2. Candidates: measures whose name tokens include the question word; exclude names
   with rank/index/pct/share/id tokens and list them with the reason.
3. Units from names and any title rows; convert to a common unit where stated.
4. Derivations: test each candidate as a difference or product of the others within
   0.5% on 99% of rows.
5. Verdict: proceed (one candidate, or all reconcilable, the choice stated) or ask.

## Statistical guards

See `checks`: role before name; units before comparison; derivable is a numeric test
with a tolerance; ask only when answers would differ; no invented totals.

## Report

Headline when asking: "'<word>' could be <a> or <b>; <b> = <a> − <c> on <share> of
rows, so the two give different totals (<total_a> vs <total_b>). Which one?" When
proceeding: the choice and why.
