---
name: chi-square-independence
version: '1.0'
status: ready
description: Test whether two categorical columns are associated, show which cells carry the association, and size
  it with Cramér's V rather than the p-value alone.
domain: statistics
level: statistics
editions:
- oss
- free
- professional
- enterprise
blogs:
- 31
- 43
roles:
  required:
  - role: dimension
    hints:
    - deal_source
    - channel
    - carrier
    - region
    - segment
  - role: outcome
    hints:
    - won
    - outcome
    - late
    - status
    - converted
  optional:
  - role: unit_id
    hints:
    - deal_id
    - shipment_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: crosstab
  uses: primitive:pandas.crosstab
  params:
    margins: true
  lane: online
  after:
  - profile
- id: chi2
  uses: primitive:scipy.stats.chi2_contingency
  params:
    correction: false
  lane: online
  after:
  - crosstab
- id: fisher
  uses: primitive:scipy.stats.fisher_exact
  params:
    when: 2x2 with an expected count under 5
  lane: online
  after:
  - chi2
- id: residuals
  uses: sql:residuals
  params:
    standardised_residuals: true
  lane: online
  query: "WITH cells AS (SELECT {dimension} AS r, {outcome} AS c, count(*) AS n FROM t GROUP BY 1, 2),\n     expected\
    \ AS (\n  SELECT r, c, n,\n         sum(n) OVER (PARTITION BY r) * sum(n) OVER (PARTITION BY c) / sum(n) OVER\
    \ () AS expected\n  FROM cells)\nSELECT r, c, n, expected, (n - expected) / sqrt(expected) AS std_residual\n\
    FROM expected ORDER BY abs((n - expected) / sqrt(expected)) DESC\n"
  after:
  - fisher
checks:
- id: expected_count_min5
  guard: Both columns are categorical with at most 12 levels each after rare-level merging; a numeric column is
    binned only when the user agrees to the bins. Every expected cell count is at least 5; otherwise a 2×2 table
    uses Fisher's exact test and a larger table merges the rare levels and says so. The association is attributed
    to cells with an absolute standardised residual above 2, not to the table as a whole.
- id: effect_size_reported
  guard: Cramér's V accompanies the chi-square statistic; a p-value is never reported alone. Every row percentage
    is shown with the count it is computed from so a 100% on three rows reads as three rows.
- id: clustered_errors
  guard: When an id column exists, repeated ids are collapsed to one row before counting; the collapse is disclosed.
- id: causal_wording
  guard: The report says "associated with", never "caused by".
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
  generator: avaloka.skills.datasets.chi_square_independence:dataset
  seed: 20261129
  planted_truth:
  - id: associated
    kind: label
    description: planted associated = true
  - id: strongest_cell
    kind: set
    description: planted strongest_cell = ["Partner", "won"]
  - id: cramers_v_range
    kind: set
    description: planted cramers_v_range = [0.1, 0.3]
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- Is win rate different by deal source?
- Are late shipments associated with a particular carrier?
- Does the support channel relate to whether the ticket was reopened?
references:
- contingency tables
- chi-square
- association vs causation
---
## Use when

Two categorical columns and the question is whether they move together: "Is win
rate related to deal source?", "Are late deliveries associated with the carrier?".
For a numeric measure across groups use `anova_group_differences`; for two shares
with a stated direction use `proportion_comparison`.

## Clarify first

- Which column is the outcome and which the factor, when both read as categories.
- Whether rare levels may be merged into "other" and at what count.
- The unit of counting (a deal, a shipment) when a table has repeated ids.

## Method

1. `recipe:profile`; collapse to one row per id when an id exists.
2. Cross-tabulate with margins; row percentages beside counts.
3. Pearson chi-square without continuity correction; Fisher's exact for a 2×2
   table with any expected count under 5.
4. Cramér's V from the statistic, the row count and the smaller dimension.
5. Standardised residuals per cell; cells above |2| are named.

## Statistical guards

See `checks`: two categoricals with few levels; expected counts checked and the
test switched or levels merged accordingly; V beside the statistic; the cells
named by residuals; counts next to percentages; associational wording.

## Report

Headline: "<target> is associated with <dimension> (χ² = <x>, df = <d>, p = <p>,
V = <v>); the <cell> cell is <above|below> expectation." The cross-tab with
percentages, a heatmap of residuals, and caveats (merged levels, the test used).
