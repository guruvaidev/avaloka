---
name: sensor-stream-anomalies
version: '1.0'
status: ready
description: Flag machines or sensors whose readings spike or drift against their own rolling median and MAD, separating
  a one-off spike from a sustained shift, over millions of readings in the lane the volume needs.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 44
roles:
  required:
  - role: measure
    hints:
    - temperature_c
    - vibration
    - pressure
    - latency_ms
    - reading
  - role: timestamp
    hints:
    - ts
    - timestamp
    - time
  - role: unit_id
    hints:
    - machine_id
    - sensor_id
    - device
    - line
  optional:
  - role: dimension
    hints:
    - plant
    - site
steps:
- id: profile
  uses: recipe:profile
  lane: sampled_online
- id: anomalies
  uses: recipe:anomalies
  params:
    per: id
  lane: batch
  after:
  - profile
- id: rolling
  uses: sql:rolling
  params:
    window: 9
    stats:
    - median
    partition: id
  lane: batch
  query: "SELECT {unit_id}, {timestamp}, {measure},\n       median({measure}) OVER (PARTITION BY {unit_id} ORDER\
    \ BY {timestamp} ROWS BETWEEN 4 PRECEDING AND 4 FOLLOWING) AS rolling_median\nFROM t\n"
  after:
  - anomalies
- id: robust_z
  uses: primitive:scipy.stats.median_abs_deviation
  params:
    scale: normal
    partition: id
  lane: batch
  after:
  - rolling
- id: drift
  uses: sql:drift
  params:
    rolling_mean: 12
    baseline: first_half_median
    sustained: 12
  lane: batch
  query: "WITH base AS (\n  SELECT {unit_id}, median({measure}) AS base_median, mad({measure}) AS base_mad\n  FROM\
    \ t WHERE {timestamp} <= (SELECT median({timestamp}) FROM t) GROUP BY 1)\nSELECT t.{unit_id}, t.{timestamp},\n\
    \       avg(t.{measure}) OVER (PARTITION BY t.{unit_id} ORDER BY t.{timestamp} ROWS 11 PRECEDING) AS rolling_mean_12,\n\
    \       (avg(t.{measure}) OVER (PARTITION BY t.{unit_id} ORDER BY t.{timestamp} ROWS 11 PRECEDING) - b.base_median)\
    \ / b.base_mad AS shift_in_mads\nFROM t JOIN base b USING ({unit_id})\n"
  after:
  - robust_z
checks:
- id: outlier_share
  guard: Median and MAD are computed per machine, never pooled, so a machine that runs hot is not an anomaly and
    a cold machine's spike is not hidden. A spike is a single reading with robust z (|x − rolling median| / MAD)
    above 5; the threshold and window are in the report. A MAD of zero (a stuck sensor) is reported as its own finding,
    not divided by.
- id: declared_before_running
  guard: A drift is a rolling mean (12 readings) more than 3 MAD above the machine's first-half median for at least
    12 consecutive readings; shorter excursions are not drifts.
- id: lane_by_volume
  guard: Over 100,000 readings the work runs in the sampled lane for the profile and the batch lane for the per-machine
    scan; the report says which findings came from a sample.
- id: scope_limit_stated
  guard: One measure at a time; joint anomalies across several sensors are the anomaly_iforest skill.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - sampled_online
  - batch
  min_lanes: 1
  essential:
  - sampled_online
  merge: union
dataset:
  generator: avaloka.skills.datasets.sensor_stream_anomalies:dataset
  seed: 20261129
  planted_truth:
  - id: drift_machines
    kind: set
    description: planted drift_machines = ["M07", "M23", "M41"]
  - id: spike_machines
    kind: set
    description: planted spike_machines = ["M12", "M35"]
  - id: max_false_machines
    kind: value
    description: planted max_false_machines = 2
  public:
  - name: UCI AI4I 2020 Predictive Maintenance
    url: https://archive.ics.uci.edu/dataset/601/ai4i+2020+predictive+maintenance+dataset
    spdx: CC-BY-4.0
    attribution: AI4I 2020 Predictive Maintenance Dataset (2020). UCI Machine Learning Repository. doi:10.24432/C5HS5C
questions:
- Which machines' temperatures are drifting up this week?
- List the sensors that spiked overnight with the timestamps.
- Is machine 23 behaving like the others on its line?
references:
- rolling statistics
- anomaly detection
- robust statistics
- outliers
---
## Use when

Many units, one reading each, over time: "Which machines are running out of
pattern?", "Which sensors spiked last night, and which are drifting?". Not for
joint anomalies across several measures (the deep `anomaly_iforest` skill), not
for a single series' level shift date (`changepoint_detection`), not for
transaction tables without a time order (`univariate_outliers`).

## Clarify first

- The unit column, if the data has both machine and sensor ids.
- The reading cadence, so the rolling windows mean something in minutes.
- Whether a known maintenance window should be excluded.

## Method

1. Profile in the sampled lane; `recipe:anomalies` per unit for the univariate view.
2. Per unit: rolling median (9), MAD-scaled robust z; a reading over 5 is a spike.
3. Per unit: rolling mean (12) against the first-half median and MAD; 12 consecutive
   readings over 3 MAD is a drift.
4. Flagged units with their series; counts of spikes and drifts.

## Statistical guards

See `checks`: per-unit thresholds; the two definitions with their numbers; MAD
floor; lane by volume with sample disclosure; one measure at a time.

## Report

Headline: "<k> of <n> machines flagged: <d> drifting (<ids>), <s> with spikes
(<ids>)." Flagged table (first anomalous timestamp, size), series chart per flagged
unit, counts figure, caveats.
