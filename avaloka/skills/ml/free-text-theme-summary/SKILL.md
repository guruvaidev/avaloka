---
name: free-text-theme-summary
version: '1.0'
status: planned
description: Find and name the themes in short free text such as survey or NPS comments, with a count and share
  per theme and quotes withheld by default, so the open-ended answers can be reported next to the scores.
domain: ml
level: ml
editions:
- oss
- free
- professional
- enterprise
blogs:
- 93
roles:
  required:
  - role: text
    hints:
    - comment
    - feedback
    - verbatim
    - reason
    - open_text
  optional:
  - role: measure
    hints:
    - score
    - nps_score
    - rating
  - role: dimension
    hints:
    - segment
    - plan
    - region
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: themes
  uses: primitive:semantic.summarise_themes
  params:
    max_themes: 8
    min_share: 0.03
  lane: sampled_online
  after:
  - profile
- id: counts
  uses: sql:counts
  params:
    aggregate: count
    by:
    - theme
    - dimension
  lane: online
  query: "-- {dimension} is the theme the semantic step assigned to each comment\nSELECT {dimension} AS theme, count(*)\
    \ AS comments,\n       count(*) * 1.0 / sum(count(*)) OVER () AS share\nFROM t WHERE {text} IS NOT NULL AND\
    \ trim({text}) NOT IN ('', 'None', 'N/A')\nGROUP BY 1 ORDER BY comments DESC\n"
  after:
  - themes
- id: by_score
  uses: primitive:scipy.stats.chi2_contingency
  params:
    table: theme_by_score_band
  lane: online
  after:
  - counts
checks:
- id: min_group_n
  guard: A theme is reported only when it holds at least 3% of comments and at least twenty comments; the rest is
    "other".
- id: robustness_cross_check
  guard: Theme discovery runs twice on disjoint halves; a theme not found in both halves is reported as unstable,
    not as a finding.
- id: small_cell_suppression
  guard: Representative quotes are withheld by default and shown only when the asker allows it and the quote cannot
    identify a person.
- id: missing_share
  guard: Literal None, N/A and empty comments are counted as "no comment", a category with its share, not dropped.
- id: expected_count_min5
  guard: A theme's link to the score is a chi-square on theme × score band with expected counts ≥ 5 and is worded
    as association; themes do not cause scores.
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
  generator: avaloka.skills.datasets.free_text_theme_summary:dataset
  seed: 20261129
  planted_truth:
  - id: n_themes
    kind: value
    description: planted n_themes = 5
  - id: top_theme
    kind: label
    description: planted top_theme = "pricing"
  - id: top_theme_share
    kind: value
    description: planted top_theme_share = 0.3
questions:
- What are the main themes in this quarter's NPS comments?
- Why are detractors unhappy, in their own words, summarised?
- Which complaint themes are more common among enterprise customers?
references:
- survey analysis
- NPS
---
## Use when

Open-ended answers need summarising: "What are customers saying in the NPS comments?",
"Why do detractors give a low score?". The themes are not known in advance. When the
categories are already fixed, use `text_column_classification`; for the score itself,
use `nps_survey_analysis`.

## Clarify first

- Whether quotes may appear in the report (default: no).
- The score column to cross-tabulate against, if any, and its bands.
- The maximum number of themes the reader wants (default eight).

## Method

1. `recipe:profile`; "None"/"N/A"/empty comments counted as "no comment".
2. `semantic.summarise_themes` (planned: the semantic_op tier) on two disjoint halves;
   themes kept when found in both and above the share floor.
3. Counts and shares per theme, by segment when asked.
4. Theme × score band chi-square for the association with the score.

## Statistical guards

The `checks` list is the contract: share and count floors; stability across halves;
quotes withheld; non-answers counted; association wording for the score link.

## Report

Headline: "<k> themes cover <c>% of <n> comments; the largest is <theme> at <share>%;
<p>% left no comment." Then the theme table, the bar chart, the theme-by-score-band
figure, and caveats (unstable themes, "other" share, no quotes shown).
