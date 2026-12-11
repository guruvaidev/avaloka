---
name: partition-cost-estimate
version: '1.0'
status: planned
description: Before a large question runs, estimate what it will read from object storage and which partitions make
  it slow (skew, small files), so the lane and clone count are chosen from the layout rather than guessed.
domain: data_engineering
level: data_engineering
editions:
- professional
- enterprise
blogs:
- 16
- 81
roles:
  required:
  - role: key
    hints:
    - path
    - uri
    - object_key
  - role: measure
    hints:
    - bytes
    - size
    - size_bytes
  optional:
  - role: dimension
    hints:
    - partition
    - dt
    - region
    - year
    - month
  - role: timestamp
    hints:
    - modified
    - last_modified
steps:
- id: listing
  uses: primitive:storage.partition_stats
  params:
    prefix: <dataset prefix>
    read_rows: false
  lane: online
- id: layout
  uses: sql:layout
  params:
    statistic: files, bytes, median file size, small-file share per partition
  lane: online
  query: "SELECT {dimension} AS partition, count(*) AS files, sum({measure}) AS bytes,\n       median({measure})\
    \ AS median_file_bytes,\n       count(*) FILTER (WHERE {measure} < 16 * 1024 * 1024) * 1.0 / count(*) AS small_file_share,\n\
    \       sum({measure}) / median(sum({measure})) OVER () AS skew_vs_median_partition\nFROM t GROUP BY 1 ORDER\
    \ BY bytes DESC\n"
  after:
  - listing
- id: fleet
  uses: primitive:avaloka.swarm_sizing.size_fleet
  params:
    from: rows and bytes of the listing
  lane: online
  after:
  - layout
checks:
- id: lane_by_volume
  guard: The estimate comes from the object listing (count, size, keys) only; no row is read until the plan is accepted.
    A file is small when under 16 MiB; the threshold is printed with the share, so a reader can disagree with it.
    The lane (online, sampled_online, batch) follows avaloka.workload thresholds on the listed bytes and the estimated
    rows; the estimate's basis is stated.
- id: outlier_share
  guard: A partition is skewed when its bytes exceed 4 × the median partition's; the ratio is reported, not a label
    alone.
- id: effect_size_reported
  guard: Read cost is given as a range from the listed bytes and the lane's sampling fraction, never a single number.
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
  generator: avaloka.skills.datasets.partition_cost_estimate:dataset
  seed: 20261129
  planted_truth:
  - id: small_file_partition
    kind: label
    description: planted small_file_partition = "dt=2026-03-14"
  - id: small_file_share_in_partition
    kind: value
    description: planted small_file_share_in_partition = 0.95
  - id: skewed_partition
    kind: label
    description: planted skewed_partition = "dt=2026-02-28"
  - id: skew_ratio_min
    kind: value
    description: planted skew_ratio_min = 4.0
questions:
- How much will a full scan of the events table read?
- Which partitions are badly laid out?
- Should this run sampled or in batch?
references:
- partitioning
- query cost
---
## Use when

A question is about to run over a large table in object storage and someone wants to
know, before it runs, how much it will read, how long, and whether the layout will
make it slow: "How big is this really?", "Why is the March partition so slow?". Not
for row-level profiling (use `data_profiling_quality`), not for the swarm's own
sizing once the lane is chosen (that is `avaloka.swarm_sizing`).

## Clarify first

- The prefix (bucket and path) the dataset lives under, and the partition scheme if
  the keys do not reveal it.
- Whether the question needs every partition or a date range.
- The storage class and region, when egress or retrieval cost matters.

## Method

1. List the prefix without reading rows: file count, bytes, partition key per file
   (**planned primitive** `storage.partition_stats`).
2. Per partition: files, bytes, median file size, small-file share (< 16 MiB).
3. Skew: each partition's bytes against the median partition; flag > 4 ×.
4. Estimated rows from bytes and a sampled row width; the lane from
   `avaloka.workload` thresholds; the clone count from `avaloka.swarm_sizing.size_fleet`.
5. Read cost as a range: full read versus the lane's sampling fraction.

## Statistical guards

See `checks`: listing only; thresholds printed; skew as a ratio; the lane from
stated thresholds; cost as a range.

## Report

Headline: "<n> files, <bytes> under <prefix>; partition <p> has <share> small files
and <q> holds <ratio> × the median; <lane> lane, <clones> clones, <range> to read."
Then the partition table and the two figures.
