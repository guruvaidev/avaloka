---
name: large-scale-aggregation-plan
version: '1.0'
status: planned
description: Decide, before any row is read, whether an aggregation question runs as a SQL push-down, as a sample
  confirmed on the full data, or as a Ray batch job, and whether a partition key lets most of the data be skipped.
domain: data_engineering
level: data_engineering
editions:
- oss
- free
- professional
- enterprise
blogs:
- 16
- 19
- 20
- 81
roles:
  required:
  - role: measure
    hints:
    - amount
    - revenue
    - quantity
    - events
    - value
  optional:
  - role: timestamp
    hints:
    - date
    - event_time
    - partition_date
  - role: dimension
    hints:
    - region
    - partition_key
    - dt
    - country
  - role: key
    hints:
    - partition_key
    - dt
    - region
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: size
  uses: primitive:avaloka.swarm_sizing.size_fleet
  params:
    from: profile
  lane: online
  after:
  - profile
- id: prune
  uses: sql:prune
  params:
    check: filter_hits_partition_key
  lane: online
  query: "SELECT dataset, rows, bytes, {key} AS partition_key,\n       CASE WHEN filter_on_partition THEN rows /\
    \ 10 ELSE rows END AS pruned_rows,\n       CASE WHEN filter_on_partition THEN bytes / 10 ELSE bytes END AS pruned_bytes\n\
    FROM t\n"
  after:
  - size
- id: cost
  uses: primitive:compute.cost_model
  params:
    aggregation: declared
    lanes:
    - online
    - sampled_online
    - batch
  lane: online
  after:
  - prune
checks:
- id: lane_by_volume
  guard: The lane cut-offs are the ones in avaloka.workload (online ≤ 100,000 rows and 50 MB; sampled ≤ 5,000,000
    rows and 1 GB; batch beyond) and are quoted, never re-estimated per run. When the question's filter hits a partition
    key, the row and byte counts are those of the matching partitions, and the lane is chosen from the pruned size.
    In the sampled lane every aggregate is computed on the sample and then confirmed on the full data by push-down
    for the sum/count/mean family; a distinct count or a percentile is reported as sampled with its error bound.
    Medians, exact distinct counts and window functions over the whole table are not sampled; they run as push-down
    when the engine can, else batch. The chosen lane, the estimated rows and bytes and the reason are written to
    the trace before execution, so a reader can see why a lane was picked.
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
  generator: avaloka.skills.datasets.large_scale_aggregation_plan:dataset
  seed: 20261129
  planted_truth:
  - id: lane_counts
    kind: value
    description: 'planted lane_counts = {"online": 10, "sampled_online": 12, "batch": 8}'
  - id: pruned_count
    kind: value
    description: planted pruned_count = 9
questions:
- How would you run 'total revenue by country for October' on the two-year event log?
- Can the median order value across all history be sampled?
- What lane does a 40 GB Parquet set partitioned by day take for a one-week question?
references:
- partitioning
- query cost
---
## Use when

The question is an aggregation over a table big enough that how it runs matters:
"Total events by country for last month over the two-year log", "Average basket by
store across all history". The skill decides the lane and the pruning before any
engine is started; it is the planner's answer to the plumbing question. Not for the
cost of a run after the fact (use `job_cost_estimate`) or for the file layout itself
(use `partition_cost_estimate`).

## Clarify first

- Nothing, usually: the decision is from the profile. The one question is whether an
  approximate answer is acceptable when the aggregate is a distinct count or a percentile.

## Method

The lane decision rules, which the planner applies in order:

1. **Prune.** If the filter names a partition key (a `dt`/date column the files are laid
   out by, or a declared partition column), count only the matching partitions.
2. **Size.** With the pruned rows and bytes, take the lane from `avaloka.workload`:
   online when rows ≤ 100,000 and bytes ≤ 50 MB; sampled when rows ≤ 5,000,000 and
   bytes ≤ 1 GB; batch otherwise.
3. **Decomposability.** Sums, counts, means and min/max split across partitions and merge
   exactly, so they can be sampled-then-confirmed or run as batch. Medians, exact
   distinct counts and whole-table window functions do not merge: push them down to the
   engine when it can hold the table, else batch, never sample.
4. **Push-down first.** When the source is a database or a DuckDB-readable file set and
   the aggregate is decomposable, the SQL runs where the data is, whatever the lane.
5. **Fleet.** In batch, `avaloka.swarm_sizing.size_fleet` gives the clone count from rows,
   bytes and partitions; one clone per partition up to the size-based count.
6. **Record.** The lane, the counts and the rule that fired go to the trace before running.

## Statistical guards

The `checks` list is the contract: thresholds come from code; prune before sizing;
sample-then-confirm only for decomposable aggregates; non-decomposable aggregates are
never sampled; the plan is recorded before the run.

## Report

Headline: "<rows> rows (<bytes>) after pruning on <key>: <lane> lane, <k> clones;
<aggregate> is <decomposable|exact-only>." Then the decision table (rule, value,
outcome), the before/after pruning figure, and caveats (estimated counts, approximate
aggregates).
