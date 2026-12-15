---
name: spc-control-charts
version: '1.0'
status: ready
description: Put a process measure on a control chart with limits from an in-control phase, apply named run rules
  to find shifts and outliers, and report capability against the customer's specification limits.
domain: operations
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 44
- 46
roles:
  required:
  - role: measure
    hints:
    - measurement
    - diameter
    - thickness
    - weight
    - temperature
    - fill_volume
  - role: timestamp
    hints:
    - timestamp
    - sample_time
    - date
  optional:
  - role: unit_id
    hints:
    - subgroup
    - sample_id
    - batch
  - role: dimension
    hints:
    - machine
    - line
    - shift
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: subgroups
  uses: sql:subgroups
  params:
    aggregates:
    - mean
    - range
    - count
    by: subgroup
  lane: online
  query: |
    SELECT {unit_id} AS subgroup, min({timestamp}) AS sampled_at,
           avg({measure}) AS xbar, max({measure}) - min({measure}) AS r, count(*) AS n
    FROM t
    GROUP BY 1
    ORDER BY sampled_at
  after:
  - profile
- id: phase_one
  uses: primitive:numpy.percentile
  params:
    window: first_half_min_25_subgroups
    limits: xbar ± A2·Rbar
  lane: online
  after:
  - subgroups
- id: autocorrelation
  uses: primitive:statsmodels.tsa.stattools.acf
  params:
    lags: 1
    flag_above: 0.5
  lane: online
  after:
  - phase_one
- id: rules
  uses: sql:rules
  params:
    rules:
    - we1_beyond_3sigma
    - we4_eight_one_side
  lane: online
  query: |
    WITH phase1 AS (
      SELECT avg(xbar) AS centre, avg(r) AS rbar FROM subgroups
      WHERE subgroup <= $phase_one_subgroups   -- phase I: the declared in-control window
    ),
    limits AS (
      SELECT centre, centre + 0.577 * rbar AS ucl, centre - 0.577 * rbar AS lcl FROM phase1   -- A2 for n = 5
    ),
    flags AS (
      SELECT s.subgroup, s.xbar,
             s.xbar > l.ucl OR s.xbar < l.lcl AS we1,
             CASE WHEN s.xbar > l.centre THEN 1 ELSE -1 END AS side
      FROM subgroups s, limits l
    )
    SELECT subgroup, xbar, we1,
           sum(side) OVER (ORDER BY subgroup ROWS BETWEEN 7 PRECEDING AND CURRENT ROW) IN (8, -8) AS we4
    FROM flags
    ORDER BY subgroup
  after:
  - autocorrelation
- id: capability
  uses: sql:capability
  params:
    statistics:
    - cp
    - cpk
    from: phase_one
  lane: online
  query: |
    -- spec limits ($lsl, $usl) come from the question, never inferred from the data
    WITH phase1 AS (
      SELECT avg(xbar) AS mean, avg(r) / 2.326 AS sigma_within   -- d2 for n = 5
      FROM subgroups WHERE subgroup <= $phase_one_subgroups
    )
    SELECT mean, sigma_within,
           ($usl - $lsl) / (6 * sigma_within) AS cp,
           least($usl - mean, mean - $lsl) / (3 * sigma_within) AS cpk
    FROM phase1
  after:
  - rules
checks:
- id: declared_before_running
  guard: Control limits are computed from a stated in-control window (phase I) and then held fixed; they are never
    recomputed from data that includes the signal being looked for. Each signal names the rule that fired (Western
    Electric 1, a point beyond 3σ; Western Electric 4, eight consecutive points on one side of the centre line)
    and the first subgroup where it did. Specification limits come from the user; they are never inferred from the
    data, and without them Cp/Cpk are not reported. WE4 alone fires about once every 128 in-control subgroups, so
    a short run that stops is listed as a possible false alarm and only a sustained run is read as a shift.
- id: stationarity
  guard: A lag-1 autocorrelation of subgroup means above 0.5 is reported, because the run rules assume independent
    subgroups and will over-signal. Cp and Cpk are reported for the in-control phase only; after a detected shift
    they are recomputed separately and labelled.
- id: min_group_n
  guard: X-bar/R limits need a constant subgroup size; uneven subgroups switch the chart to I-MR and the report
    says so.
outputs:
- metric
- chart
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
  generator: avaloka.skills.datasets.spc_control_charts:dataset
  seed: 20261129
  planted_truth:
  - id: shift_at_subgroup
    kind: value
    description: planted shift_at_subgroup = 140
  - id: shift_detect_within
    kind: value
    description: planted shift_detect_within = 10
  - id: outlier_subgroups
    kind: set
    description: planted outlier_subgroups = [60, 110]
  - id: cpk_phase_one_range
    kind: set
    description: planted cpk_phase_one_range = [1.1, 1.55]
  public:
  - name: UCI SECOM
    url: https://archive.ics.uci.edu/dataset/179/secom
    spdx: CC-BY-4.0
    attribution: McCann, M. & Johnston, A. (2008). SECOM. UCI Machine Learning Repository. doi:10.24432/C54305
questions:
- Did the diameter process shift this month, and when?
- Which samples are out of control on the fill line?
- What is our Cpk against the ±0.5 mm specification?
references:
- SPC
- control charts
- capability
- autocorrelation
---
## Use when

A measured process has to be watched for change: "Did the fill weight drift after
the tooling change?", "Is the line capable of the ±0.5 mm spec?". Not for finding
which factor is behind a bad rate (`late_delivery_root_cause`), not for one-off
outliers in a table (`univariate_outliers`), not for model-based detection over
many sensors (`sensor_stream_anomalies`, or the `anomaly_iforest` deep skill).

## Clarify first

- The subgroup definition and size, or that readings are individuals (I-MR).
- The in-control window to take limits from (the first half of the data by default, at least 25 subgroups).
- The specification limits, if capability is wanted.

## Method

1. `recipe:profile`; subgroup means and ranges in SQL.
2. Phase I: centre line and limits from the first window (X-bar ± A2·R-bar; R chart
   limits D3·R-bar and D4·R-bar), held fixed.
3. Lag-1 autocorrelation of the subgroup means.
4. Run rules over the whole series: WE1 (beyond 3σ) and WE4 (eight in a row one side).
5. Cp and Cpk from the phase-I mean and within-subgroup σ (R-bar/d2) against the specs.

## Statistical guards

See `checks`: fixed phase-I limits; rules named; spec limits from the user;
autocorrelation flagged; constant subgroup size; capability on the in-control phase.

## Report

Headline: "The process shifted at subgroup <k> (WE4 fired at <k+j>); <n> points beyond
3σ at <list>; phase-I Cpk = <cpk>." Then the X-bar and R charts with limits, the signal
table and caveats.
