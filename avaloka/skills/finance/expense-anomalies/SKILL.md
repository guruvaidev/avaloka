---
name: expense-anomalies
version: '1.0'
status: ready
description: Screen expense or payment lines against declared audit rules (weekend postings, near-duplicates, amounts
  just under an approval limit, outlier amounts, Benford first-digit conformity) and list every hit for review.
domain: finance
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 24
roles:
  required:
  - role: measure
    hints:
    - amount
    - expense_amount
    - total
    - value
  - role: timestamp
    hints:
    - expense_date
    - posting_date
    - date
  - role: item
    hints:
    - vendor
    - supplier
    - payee
    - merchant
  optional:
  - role: unit_id
    hints:
    - employee_id
    - submitter
    - approver
  - role: dimension
    hints:
    - category
    - cost_centre
    - department
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: rules
  uses: sql:rules
  params:
    declared:
    - weekend_posting
    - near_duplicate
    - under_limit
    - round_amount
  lane: online
  query: |
    SELECT 'weekend_posting' AS rule, 'day of week is Saturday or Sunday' AS definition
    UNION ALL SELECT 'near_duplicate', 'same {item} and {measure} within 1 day'
    UNION ALL SELECT 'under_limit', 'within 2% below an approval limit and round to 10'
    UNION ALL SELECT 'round_amount', 'amount is a multiple of 100'
  after:
  - profile
- id: weekend
  uses: sql:weekend
  params:
    rule: day of week is Saturday or Sunday, grouped by submitter
  lane: online
  query: |
    SELECT {unit_id} AS submitter,
           count(*) FILTER (WHERE dayofweek({timestamp}) IN (0, 6)) AS weekend_lines,
           count(*) AS lines,
           count(*) FILTER (WHERE dayofweek({timestamp}) IN (0, 6)) * 1.0 / count(*) AS weekend_share
    FROM t
    GROUP BY 1
    HAVING weekend_lines > 0
    ORDER BY weekend_lines DESC
  after:
  - rules
- id: near_duplicates
  uses: sql:near_duplicates
  params:
    key:
    - vendor
    - amount
    date_tolerance_days: 1
  lane: online
  query: |
    SELECT a.{item} AS vendor, a.{measure} AS amount, a.{timestamp} AS date_a, b.{timestamp} AS date_b,
           a.{timestamp} = b.{timestamp} AS exact_duplicate
    FROM (SELECT *, row_number() OVER () AS rn FROM t) a
    JOIN (SELECT *, row_number() OVER () AS rn FROM t) b
      ON a.{item} = b.{item} AND a.{measure} = b.{measure}
     AND abs(date_diff('day', a.{timestamp}, b.{timestamp})) <= 1
     AND a.rn < b.rn
    ORDER BY 1, 2, 3
  after:
  - weekend
- id: under_limit
  uses: sql:under_limit
  params:
    band_below_limit_pct: 2
    round_to: 10
  lane: online
  query: |
    SELECT {item} AS vendor, {unit_id} AS submitter, {timestamp} AS date, {measure} AS amount, lim.limit_amount
    FROM t, (SELECT unnest([5000, 10000, 25000]) AS limit_amount) lim   -- limits from the question
    WHERE {measure} < lim.limit_amount
      AND {measure} >= lim.limit_amount * 0.98
      AND {measure} = round({measure} / 10) * 10
    ORDER BY {measure} DESC
  after:
  - near_duplicates
- id: outliers
  uses: recipe:anomalies
  params:
    by: vendor
  lane: sampled_online
  after:
  - under_limit
- id: robust_scale
  uses: primitive:scipy.stats.median_abs_deviation
  params:
    scale: normal
  lane: online
  after:
  - outliers
- id: benford_counts
  uses: sql:benford_counts
  params:
    digit: first
    by: vendor
    min_n: 200
  lane: online
  query: |
    SELECT {item} AS vendor, left(CAST(CAST(abs({measure}) AS BIGINT) AS VARCHAR), 1) AS first_digit, count(*) AS n
    FROM t
    WHERE abs({measure}) >= 1
      AND {item} IN (SELECT {item} FROM t GROUP BY 1 HAVING count(*) >= 200)
    GROUP BY 1, 2
    ORDER BY 1, 2
  after:
  - robust_scale
- id: benford_test
  uses: sql:benford_test
  params:
    test: chi-square goodness of fit against the Benford proportions, p < 0.001 flags
  lane: online
  query: |
    WITH expected AS (
      SELECT d AS first_digit, log10(1 + 1.0 / d) AS p FROM (SELECT unnest(range(1, 10)) AS d)
    ),
    obs AS (
      SELECT vendor, CAST(first_digit AS INTEGER) AS first_digit, n, sum(n) OVER (PARTITION BY vendor) AS total
      FROM benford_counts
    )
    SELECT o.vendor, o.total AS lines,
           sum(power(o.n - e.p * o.total, 2) / (e.p * o.total)) AS chi_square,
           avg(abs(o.n * 1.0 / o.total - e.p)) AS mean_abs_deviation
    FROM obs o JOIN expected e USING (first_digit)
    GROUP BY 1, 2
    ORDER BY chi_square DESC
  after:
  - benford_counts
checks:
- id: declared_before_running
  guard: The rule list and its thresholds are written into the report before any row is read, so a hit is a rule
    firing and not a judgement. The under-limit rule runs only with a limit from the question or the data; when
    none is known it asks instead of guessing.
- id: duplicates
  guard: A near-duplicate is the same vendor and amount within one day; exact-row duplicates are counted separately
    so a re-posted line is not mistaken for a split payment.
- id: outlier_share
  guard: Amount outliers use the median and MAD within each vendor with at least 30 lines; a global threshold is
    never applied across vendors with different scales.
- id: min_group_n
  guard: First-digit conformity is tested per vendor only when the vendor has at least 200 lines, with a chi-square
    goodness-of-fit p-value rather than a fixed deviation threshold, because the deviation's sampling noise shrinks
    with n.
- id: rows_listed_not_deleted
  guard: Hits are listed with their rows for review; nothing is removed, corrected or labelled fraudulent.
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
  generator: avaloka.skills.datasets.expense_anomalies:dataset
  seed: 20261129
  planted_truth:
  - id: weekend_entries
    kind: value
    description: planted weekend_entries = 25
  - id: weekend_employee
    kind: label
    description: planted weekend_employee = "E042"
  - id: near_duplicate_pairs
    kind: value
    description: planted near_duplicate_pairs = 10
  - id: under_limit_entries
    kind: value
    description: planted under_limit_entries = 6
  - id: benford_vendor
    kind: label
    description: planted benford_vendor = "Acme Supplies"
questions:
- Which expense lines were posted on weekends, and by whom?
- Are there duplicate vendor payments in the last quarter?
- Which vendors have amount patterns that do not look natural?
references:
- audit analytics
- Benford's law
- outliers
- robust statistics
---
## Use when

An audit or finance team wants the lines a sample would miss: "Which expense lines
look unusual?", "Are there duplicate payments or amounts just under the approval
limit?". Not for scoring fraud probability (the `fraud` deep skill), not for a
single-series anomaly scan (use `univariate_outliers`).
A learned multivariate detector over many expense attributes is the deep skill `anomaly-iforest`; this skill is the declared audit rules.

## Clarify first

- The approval limit(s), if an under-limit rule is wanted and none is in the data.
- Who the submitter column is, for the weekend rule.
- Whether exact duplicates are expected (recurring charges) so they are listed, not flagged.

## Method

1. `recipe:profile`; write the rule list with thresholds into the report.
2. Weekend postings by submitter (count, share of that submitter's lines).
3. Near-duplicates: same vendor and amount within one day; exact duplicates separately.
4. Under-limit: amounts in the 2 percent band below each limit that are also round to 10.
5. Outliers: `recipe:anomalies` by vendor; robust z from median and MAD, vendors with ≥ 30 lines.
6. Benford: first-digit counts per vendor with ≥ 200 lines; a chi-square goodness-of-fit
   test against the Benford proportions, flagged at p < 0.001; the mean absolute deviation
   is printed beside it as the size of the departure.

## Statistical guards

Each rule is declared before it runs, needs a stated threshold, and has a minimum
sample where a distribution is involved (30 for MAD, 200 for Benford). Hits are rows
for a reviewer; the report never says fraud.

## Report

Headline: "<n> lines hit <k> rules: <counts by rule>; vendor <v> departs from Benford
(p < 0.001, MAD <value>)." Then one table per rule with the rows, the per-vendor Benford table, and
caveats (limits assumed, vendors too small to score).
