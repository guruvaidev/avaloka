---
name: pnl-ledger
version: "1.0"
status: planned
description: Profit and loss from a journal or general ledger, with trial balance, double-entry integrity, variance against prior period and journal anomalies
domain: finance
level: data_engineering
editions: [oss, free, professional, enterprise]
roles:
  required:
    - {role: account_code}
    - {role: timestamp, hints: [posting_date, period_end]}
    - {role: amount, hints: [net_amount, signed_amount]}
  optional:
    - {role: debit}
    - {role: credit}
    - {role: journal_id}
    - {role: period}
    - {role: segment, hints: [cost_center, department, entity]}
    - {role: text, hints: [memo, narration]}
steps:
  - {id: s1, uses: recipe:profile, lane: integrity}
  - {id: s2, uses: primitive:trial_balance, params: {debit: $debit, credit: $credit, amount: $amount, journal: $journal_id, period: $timestamp}, lane: integrity, after: [s1]}
  - {id: s3, uses: primitive:pnl_rollup, params: {account: $account_code, amount: $amount, period: $timestamp, by: $segment}, lane: pnl, after: [s2]}
  - {id: s4, uses: primitive:variance_vs_prior, params: {rollup: s3, compare: prior_period}, lane: pnl, after: [s3]}
  - {id: s5, uses: primitive:journal_anomalies, params: {amount: $amount, journal: $journal_id, time: $timestamp, text: $text}, lane: anomalies, after: [s1]}
  - {id: s6, uses: recipe:compare_periods, params: {measure: $amount, time: $timestamp, dimension: $account_code}, lane: pnl, after: [s3]}
checks: [double_entry_balance, period_completeness, duplicates, unit_consistency, min_rows, outlier_share]
outputs: [table, chart, metric, report_section, notebook]
swarm:
  lanes: [integrity, pnl, anomalies]
  min_lanes: 2
  essential: [integrity, pnl]
  merge: worst_verdict
dataset:
  generator: avaloka.skills.datasets.ledger:generate
  seed: 7
  planted_truth:
    - {id: unbalanced_journals, kind: set, description: "the 4 journal ids whose debits and credits differ"}
    - {id: misposted_entries, kind: set, description: "the 6 entries posted to a revenue account that belong in expenses, by memo and sign"}
    - {id: net_income, kind: value, description: "the planted net income for the year, 1,284,000"}
    - {id: duplicate_journals, kind: count, description: "the 3 journals posted twice"}
    - {id: period_end_spike_months, kind: set, description: "the 2 months with a planted spike of round-amount manual journals in the last two days"}
  public:
    - {name: "SEC Financial Statement Data Sets", url: "https://www.sec.gov/data-research/sec-markets-data/financial-statement-data-sets", spdx: LicenseRef-US-Government-Public-Domain, attribution: "U.S. Securities and Exchange Commission, Financial Statement Data Sets (public domain, U.S. Government work)"}
questions:
  - "Give me a P&L from this general ledger for the last year"
  - "Do the journals balance, and which ones don't?"
  - "Which expense lines moved most against the prior quarter?"
  - "Find suspicious or misposted journal entries"
  - "Roll up the ledger into revenue, cost of sales and operating expenses by department"
references: [Double-entry bookkeeping, Trial balance, Chart of accounts and roll-ups, Variance analysis, Journal entry testing]
---
## Use when
The data is a journal, general ledger or trial-balance export (account codes with debits and credits or signed amounts over posting dates) and the question is about profit and loss, balances, variances or the integrity of postings.

## Clarify first
Ask how the sign is encoded when there is a single amount column and no debit or credit column and the account codes do not settle it (debits positive vs credits positive). Ask which account-code ranges are revenue, cost of sales and operating expense only when the codes carry no recognisable chart-of-accounts prefix; otherwise use the standard ranges and say so.

## Method
Integrity lane: every journal's debits equal its credits, every period's totals balance, duplicate journals are counted. P&L lane: accounts roll up to revenue, cost of sales, gross profit, operating expenses and net income by period and segment; each line's variance against the prior period and the compare_periods recipe on the same measure as a cross-check. Anomalies lane: round amounts, period-end spikes of manual journals, entries whose memo contradicts the account class, and duplicate postings.

## Statistical guards
A ledger that does not balance within rounding refuses the P&L as double_entry_balance and reports the unbalanced journals instead. Missing periods are shown, never interpolated. Amount units and currency are checked for consistency. Anomaly lists are flags for review, not conclusions; the wording says "for review".

## Report
Headline: net income for the period with the change against prior, and whether the ledger balanced. Tables: P&L tree by period, variance table, unbalanced and duplicate journals, entries for review. Charts: revenue and expense by period, variance waterfall. Evidence: trial balance totals, duplicate count, roll-up mapping used.
