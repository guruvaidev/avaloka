---
name: nps-survey-analysis
version: '1.0'
status: ready
description: Compute NPS with a bootstrap interval, compare segments that have enough responses, count "None" and
  "N/A" as the answers they are, and report non-response without quoting anyone.
domain: marketing
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 93
roles:
  required:
  - role: measure
    hints:
    - score
    - nps_score
    - likelihood_to_recommend
    - rating
  optional:
  - role: dimension
    hints:
    - segment
    - plan
    - region
    - reason
  - role: text
    hints:
    - comment
    - verbatim
    - feedback
  - role: timestamp
    hints:
    - response_date
    - survey_date
  - role: unit_id
    hints:
    - response_id
    - respondent_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: nps
  uses: sql:nps
  params:
    promoter: '>= 9'
    detractor: <= 6
    scale_check: 0_to_10
  lane: online
  query: |
    SELECT count(*) FILTER (WHERE {measure} IS NOT NULL) AS respondents,
           count(*) FILTER (WHERE {measure} IS NULL) AS non_response,
           count(*) FILTER (WHERE {measure} < 0 OR {measure} > 10) AS out_of_scale,
           100.0 * (count(*) FILTER (WHERE {measure} >= 9) - count(*) FILTER (WHERE {measure} <= 6))
             / count(*) FILTER (WHERE {measure} IS NOT NULL) AS nps
    FROM t
  after:
  - profile
- id: interval
  uses: primitive:scipy.stats.bootstrap
  params:
    statistic: nps
    n_resamples: 2000
    method: percentile
  lane: online
  after:
  - nps
- id: segments
  uses: recipe:segment
  params:
    dimension: segment
    min_n: 100
  lane: online
  after:
  - interval
- id: reasons
  uses: sql:reasons
  params:
    keep_default_na: false
    categories_include:
    - None
    - N/A
  lane: online
  query: |
    SELECT coalesce(CAST({text} AS VARCHAR), '<no answer>') AS reason, count(*) AS responses,
           count(*) * 1.0 / sum(count(*)) OVER () AS share
    FROM t GROUP BY 1 ORDER BY responses DESC
  after:
  - segments
checks:
- id: unit_consistency
  guard: Scores must lie in 0–10; a 1–5 or 1–7 scale is not NPS and the skill reports a mean instead and says why.
- id: interval_coverage_backtested
  guard: The NPS interval is a percentile bootstrap, not a normal approximation, because NPS is a difference of
    two proportions from the same respondents.
- id: min_group_n
  guard: A segment with fewer than 100 responses is listed with its count but not compared; the lowest segment is
    named only among the compared ones.
- id: missing_share
  guard: The strings None, N/A and similar are categories in the reason column and are counted; only a truly missing
    value is non-response, and the file is read with keep_default_na off. The non-response rate per question is
    reported and the NPS is labelled "of respondents"; no imputation.
- id: small_cell_suppression
  guard: Free-text answers are summarised by count of coded categories only; no comment is quoted in the report.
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
  generator: avaloka.skills.datasets.nps_survey_analysis:dataset
  seed: 20261129
  planted_truth:
  - id: nps
    kind: value
    description: planted nps = 32
  - id: low_segment
    kind: label
    description: planted low_segment = "enterprise"
  - id: low_segment_nps
    kind: value
    description: planted low_segment_nps = 10
  - id: top_reason
    kind: label
    description: planted top_reason = "None"
  public:
  - name: UCI Bank Marketing
    url: https://archive.ics.uci.edu/dataset/222/bank+marketing
    spdx: CC-BY-4.0
    attribution: Moro, S., Rita, P. & Cortez, P. (2014). Bank Marketing. UCI Machine Learning Repository. doi:10.24432/C5K306
questions:
- What is our NPS this quarter, with a confidence interval?
- Which customer segment is least likely to recommend us?
- What reasons do detractors give most often?
references:
- survey analysis
- NPS
- bootstrap
---
## Use when

A 0–10 recommendation score with optional reasons: "What is our NPS and is it
different for enterprise?", "What is the most common reason detractors give?".
For a 1–5 satisfaction scale the skill reports a mean with a bootstrap interval
and says it is not NPS.

## Clarify first

- Which column is the 0–10 score and which is the segment.
- Whether the reason column was free text that has been coded, or raw verbatims.
- The survey period, when responses span several waves.

## Method

1. Scale check; NPS = % scoring 9–10 minus % scoring 0–6.
2. Percentile bootstrap (2,000 resamples) for the NPS interval.
3. `recipe:segment` on NPS by segment for segments with 100+ responses.
4. Reason counts with "None"/"N/A" kept as categories; non-response from true nulls.

## Statistical guards

See `checks`: scale verified; bootstrap interval; segment floor; N/A is an
answer; non-response reported; no verbatims.

## Report

Headline: "NPS <value> (<interval>) from <n> respondents; <segment> is lowest at
<value>. The most common reason given is <reason> (<share>); <x>% gave no
reason." Interval figure, segment table with counts, reason table, caveats.
