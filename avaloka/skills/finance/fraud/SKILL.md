---
name: fraud
version: "1.0"
status: planned
description: Find fraud rings and velocity bursts across the transaction, account and device sources a user has connected
domain: finance
level: data_science
editions: [oss, free, professional, enterprise]
sources: {min: 1, max: 3}
roles:
  required:
    - {role: entity_id, hints: [card_id, payer_id]}
    - {role: timestamp, hints: [txn_time, transaction_date]}
    - {role: amount}
  optional:
    - {role: merchant_id}
    - {role: device_id, hints: [ip, ip_address]}
    - {role: account_id}
    - {role: location}
    - {role: fraud_flag}
steps:
  - {id: s1, uses: recipe:profile, lane: features}
  - {id: s2, uses: primitive:entity_resolution, params: {keys: [$entity_id, $account_id, $device_id]}, lane: linking, after: [s1]}
  - {id: s3, uses: primitive:velocity_features, params: {entity: $entity_id, time: $timestamp, amount: $amount, windows: [1h, 24h, 7d]}, lane: features, after: [s1]}
  - {id: s4, uses: primitive:isolation_forest, params: {features: [$amount, velocity_1h, velocity_24h, distinct_merchants_24h], contamination: 0.01}, lane: iforest, after: [s3]}
  - {id: s5, uses: primitive:rules_engine, params: {rules: [burst_1h_gt_10, amount_gt_p999, new_device_high_amount]}, lane: rules, after: [s3]}
  - {id: s6, uses: primitive:graph_components, params: {shared: [$device_id, $merchant_id], min_size: 3}, lane: graph, after: [s2]}
  - {id: s7, uses: primitive:fraud_vote, params: {min_votes: 2}, lane: features, after: [s4, s5, s6]}
checks: [duplicates, fanout_join, entity_match_precision, contamination_bound, baseline_to_beat, multiple_testing_control, causal_wording]
outputs: [table, chart, metric, report_section, notebook]
swarm:
  lanes: [features, linking, iforest, rules, graph]
  min_lanes: 2
  essential: [features, iforest]
  merge: union
dataset:
  generator: avaloka.skills.datasets.fraud:generate
  seed: 7
  planted_truth:
    - {id: ring_members, kind: set, description: "the 12 account ids that share 3 devices and transact in a 90-minute window"}
    - {id: burst_entities, kind: set, description: "the 8 entities with > 10 transactions in one hour against a base rate of 0.4/hour"}
    - {id: cross_source_links, kind: count, description: "the 40 account ids that appear in all three sources under different spellings"}
    - {id: fraud_share, kind: value, description: "the planted fraud share, 0.012"}
questions:
  - "Find fraud rings across all my connected data sources"
  - "Which accounts show suspicious transaction bursts this month?"
  - "Are there groups of cards sharing devices that look like a ring?"
  - "Flag unusual payments across transactions and logins"
  - "Which merchants attract most of the suspicious activity?"
references: [Anomaly detection, Isolation forests, Entity resolution and record linkage, Graph analytics for fraud, Precision and recall under class imbalance]
---
## Use when
The question is about suspicious, fraudulent or abusive activity in transactional data, with or without a known fraud label. With two or three sources (transactions, accounts, devices or logins) the skill links entities across them first; with one file it runs the velocity and isolation-forest lanes alone.

## Clarify first
Ask only when a required role has no candidate or more than one: which column identifies the paying entity (card, account, customer), and which is the transaction time when several timestamps exist (posted vs authorised). Never ask about optional roles; a missing device or merchant column removes the graph lane and the report says so.

## Method
Profile, then resolve entities across sources by exact and normalised keys (case, leading zeros, prefixes), reporting the match precision on an overlap sample. Compute per-entity velocity features in sliding windows. Three detector lanes run independently: an isolation forest over amount and velocity features with a declared contamination bound; a rules engine over the same features with thresholds written in the report; connected components over shared devices and merchants with a minimum ring size. The vote merges candidates: an entity is reported when at least two lanes flag it, and each lane's own list is kept as evidence.

## Statistical guards
Duplicates are removed before counting velocity. A join whose row count exceeds 1.5x either side refuses as fanout_join. The flagged share must stay within the contamination bound or the rule, not the data, is suspect (qualified). With a fraud_flag present the merged list must beat the most-frequent-class and a random-ranking baseline on precision at k, or the run is qualified, never a success. Ring sizes and burst thresholds are tested with a Bonferroni-adjusted level across entities. Wording stays associational: a flag is "unusual", never "fraud", unless a label confirms it.

## Report
Headline: how many entities flagged, by how many lanes, over what share of rows. Tables: the voted list with per-lane flags, the rings as component tables, the velocity bursts with their windows. Charts: flagged share by day, ring graph summary, amount distribution with the flagged tail. Evidence: contamination bound, match precision, baseline comparison when a label exists.

## Editions
OSS and Free run the two essential lanes over uploaded files; database and object-store sources are Pro and Enterprise (docs/EDITIONS.md). The two-lane answer is a correct, smaller answer: it reports velocity bursts and isolation-forest outliers and says that linking, rules and graph lanes did not run.
