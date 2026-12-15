---
name: text-classification-baseline
version: '1.0'
status: planned
description: Sort short free text (survey verbatims, ticket subjects, product names) into a handful of topics with
  a baseline that is scored against the majority label, once a local embedding primitive exists.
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
    - verbatim
    - comment
    - subject
    - description
    - feedback
  optional:
  - role: outcome
    hints:
    - topic
    - category
    - label
  - role: measure
    hints:
    - score
    - rating
  - role: unit_id
    hints:
    - response_id
    - ticket_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: na_as_category
  uses: sql:na_as_category
  params:
    rule: N/A, None and blank are categories unless the asker says otherwise
  lane: online
  query: |
    SELECT CASE WHEN {text} IS NULL OR trim({text}) = '' THEN '<blank>'
                WHEN trim({text}) IN ('N/A', 'None', 'NA', '-') THEN trim({text})
                ELSE 'text' END AS kind,
           count(*) AS rows
    FROM t GROUP BY 1
  after:
  - profile
- id: embed
  uses: primitive:text.embed
  lane: online
  after:
  - na_as_category
- id: baseline
  uses: primitive:sklearn.dummy.DummyClassifier
  params:
    strategy: most_frequent
  lane: online
  after:
  - embed
- id: classify
  uses: primitive:sklearn.linear_model.LogisticRegression
  params:
    true: embeddings
  lane: online
  after:
  - baseline
- id: score
  uses: primitive:sklearn.metrics.f1_score
  params:
    average: macro
  lane: online
  after:
  - classify
checks:
- id: small_cell_suppression
  guard: Embeddings are computed inside the perimeter; verbatims are never sent to a hosted model.
- id: baseline_to_beat
  guard: The majority-label baseline's macro-F1 is reported before the classifier's.
- id: grouped_cv
  guard: Macro-F1 and the confusion matrix come from a stratified holdout of at least 25%.
- id: missing_share
  guard: Blank, N/A and None responses are counted as a category, not dropped as missing, unless the asker says
    they are missing.
- id: scope_limit_stated
  guard: Without labels the skill clusters embeddings and asks the user to name the clusters; it never invents topic
    labels as facts. Verbatims under five tokens are flagged as weak evidence for any topic.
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
  generator: avaloka.skills.datasets.text_classification_baseline:dataset
  seed: 20261129
  planted_truth:
  - id: n_topics
    kind: value
    description: planted n_topics = 3
  - id: topic_counts
    kind: set
    description: planted topic_counts = [200, 200, 200]
questions:
- What are the three main things people write in the comment box?
- Sort these tickets into delivery, pricing and support.
- How many survey answers are actually 'no comment'?
references:
- text classification
- bag of words
- baselines
---
## Use when

Survey answers, ticket subjects or product descriptions need sorting into a few
topics: "what are customers complaining about?". Planned: it waits for the `text.embed`
primitive (local sentence embeddings). Until then `nps_survey_analysis` handles the
numeric part of a survey and treats verbatims as categories by exact value.

## Clarify first

- Whether topic labels exist for some rows, or the topics are to be discovered.
- How blank and "N/A" answers should be read (default: a category of their own).
- Whether the text may leave the environment (default: no; embeddings are local).

## Method

1. Profile; count blanks and "N/A" as categories.
2. Local embeddings (`text.embed`, planned).
3. Majority-label baseline; logistic regression on embeddings; stratified holdout.
4. Topic counts, confusion matrix, three example verbatims per topic.

## Statistical guards

See `checks`: text stays local; baseline first; holdout only; "N/A" is a category;
unlabelled text is clustered and named by the user; short texts flagged.

## Report

Headline: "<n> responses fall into <k> topics: <topic> <share>%, ...; the classifier
reaches macro-F1 <f> against a baseline of <f0>." Then the counts, the confusion matrix,
examples and caveats.
