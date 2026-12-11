---
name: job-cost-estimate
version: '1.0'
status: planned
description: Estimate what an analysis run will cost in wall-clock, compute and model calls from the data size and
  lane, using past runs as the calibration, and reconcile the estimate against the actual run afterwards.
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
- 61
- 81
roles:
  required:
  - role: measure
    hints:
    - rows
    - bytes
    - wall_seconds
    - model_calls
    - cost
  - role: dimension
    hints:
    - lane
    - engine
    - recipe_id
  optional:
  - role: timestamp
    hints:
    - started_at
    - run_date
  - role: unit_id
    hints:
    - run_id
    - job_id
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: partition_stats
  uses: primitive:storage.partition_stats
  params:
    prefix: declared
  lane: online
  after:
  - profile
- id: calibrate
  uses: primitive:statsmodels.OLS
  params:
    spec: wall_seconds ~ rows + bytes by lane
    robust: HC3
  lane: online
  after:
  - partition_stats
- id: estimate
  uses: primitive:compute.cost_model
  params:
    inputs:
    - rows
    - bytes
    - lane
    - model_calls
  lane: online
  after:
  - calibrate
- id: reconcile
  uses: sql:reconcile
  params:
    compare: estimate_vs_actual
    tolerance_pct: 25
  lane: online
  query: |
    -- until compute.cost_model ships, the estimate is each lane's median seconds per million rows;
    -- rows is the run log's literal column (the Method names it)
    WITH rate AS (SELECT {dimension} AS lane, median({measure} / (rows / 1e6)) AS seconds_per_million
                  FROM t GROUP BY 1),
         estimates AS (SELECT t.{unit_id}, t.{dimension} AS lane, t.{measure} AS actual_seconds,
                              (t.rows / 1e6) * rate.seconds_per_million AS estimate_seconds
                       FROM t JOIN rate ON rate.lane = t.{dimension})
    SELECT {unit_id}, lane, actual_seconds, estimate_seconds,
           abs(actual_seconds - estimate_seconds) / estimate_seconds AS miss_share
    FROM estimates WHERE abs(actual_seconds - estimate_seconds) / estimate_seconds > 0.25
  after:
  - estimate
checks:
- id: lane_by_volume
  guard: Seconds per million rows are fitted per lane from at least ten past runs of that lane; a lane with fewer
    runs uses the pooled fit and the estimate says so. Model-call cost is estimated from the recipe or plan's step
    count and priced per call from the configured routing, separately from compute, so a local model shows zero
    spend.
- id: interval_coverage_backtested
  guard: The estimate is a range from the residual spread of past runs (p10–p90), never a single number.
- id: control_total_tie_out
  guard: Every estimate is compared with the actual run and a miss beyond 25% is recorded, so the calibration drifts
    with the deployment rather than the laptop it was written on.
- id: declared_before_running
  guard: Compute prices come from the deployment's configuration; there is no hardcoded cloud price list.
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
  generator: avaloka.skills.datasets.job_cost_estimate:dataset
  seed: 20261129
  planted_truth:
  - id: seconds_per_million_rows
    kind: value
    description: planted seconds_per_million_rows = 4.0
  - id: bytes_coefficient
    kind: value
    description: planted bytes_coefficient = 0.0
  - id: worst_variance_lane
    kind: label
    description: planted worst_variance_lane = "batch"
questions:
- How long will the full two-year churn analysis take on the cluster?
- What did last night's batch run cost against what we estimated?
- Is the sampled lane's estimate for this file under a minute?
references:
- query cost
- partitioning
---
## Use when

Before a large run: "How long will this take and what will it cost?"; after a run:
"Was that in line with the estimate?". The input is a log of past runs (rows, bytes,
lane, seconds, model calls). For the lane decision itself use
`large_scale_aggregation_plan`; for the file layout use `partition_cost_estimate`.

## Clarify first

- The compute price per unit for the deployment, when cost in money is asked for
  (never defaulted).
- Whether the estimate is for the sampled or the full-data lane when both are possible.

## Method

1. `recipe:profile` of the run log; runs with missing lane or seconds excluded and counted.
2. `storage.partition_stats` (planned) for the target's rows and bytes without reading it.
3. Calibration: wall seconds on rows and bytes per lane (OLS, HC3); the slope per lane is
   seconds per million rows; the residual p10–p90 is the range.
4. `compute.cost_model` (planned) combines compute (seconds × price) and model calls
   (steps × price per call) into the estimate.
5. After the run, actual vs estimate; misses beyond 25% recorded for recalibration.

## Statistical guards

The `checks` list is the contract: per-lane fits with a minimum run count; a range not a
point; model calls priced separately; reconciliation after every run; no hardcoded prices.

## Report

Headline: "Estimated <lo>–<hi> seconds in the <lane> lane for <rows> rows; <k> model
calls (<spend>)." Then the component table, the estimate-vs-actual history, and caveats
(pooled fit used, lanes with few runs).
