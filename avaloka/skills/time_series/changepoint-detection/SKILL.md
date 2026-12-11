---
name: changepoint-detection
version: '1.0'
status: ready
description: Find the dates where a series' level shifted, by binary segmentation with a BIC penalty and a minimum
  segment length, and report the before and after means for each shift.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 18
- 44
roles:
  required:
  - role: measure
    hints:
    - throughput
    - latency
    - defect_rate
    - conversion
    - temperature
  - role: timestamp
    hints:
    - date
    - ts
    - day
  optional:
  - role: dimension
    hints:
    - machine_id
    - line
    - region
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: regularise
  uses: sql:regularise
  params:
    aggregate: mean
    by: period
  lane: online
  query: 'SELECT date_trunc(''day'', {timestamp}) AS period, avg({measure}) AS value

    FROM t GROUP BY 1 ORDER BY 1

    '
  after:
  - profile
- id: noise_scale
  uses: primitive:scipy.stats.median_abs_deviation
  params:
    true: first_differences
  lane: online
  after:
  - regularise
- id: segment
  uses: sql:segment
  params:
    method: binary_segmentation
    penalty: bic
    min_segment: 14
  lane: online
  query: "WITH centred AS (SELECT period, value, value - avg(value) OVER () AS deviation FROM regularise)\nSELECT\
    \ period, value,\n       sum(deviation) OVER (ORDER BY period ROWS UNBOUNDED PRECEDING) AS cusum\nFROM centred\
    \ ORDER BY period\n"
  after:
  - noise_scale
- id: cusum
  uses: primitive:numpy.percentile
  params:
    chart: cusum_of_deviations
  lane: online
  after:
  - segment
checks:
- id: min_periods
  guard: No segment may be shorter than 14 periods; a shift closer than that to another or to either end is not
    reported.
- id: declared_before_running
  guard: A split is accepted only when its drop in squared error exceeds a BIC penalty (robust noise variance ×
    log n); the penalty value is in the report.
- id: effect_size_reported
  guard: Every changepoint is shown with the mean before and after and the size of the shift in the measure's units;
    a date without the shift size is not a finding.
- id: right_censoring
  guard: A changepoint within the last 7 periods is labelled provisional, because the segment after it has not had
    time to confirm.
- id: stationarity
  guard: When the series has a steady slope, segmentation on the mean fragments it; the slope is tested first (trend_decomposition)
    and a sloping series is detrended before searching.
- id: scope_limit_stated
  guard: The method is binary segmentation; it can miss closely spaced shifts, and the report says so until the
    PELT primitive ships.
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
  generator: avaloka.skills.datasets.changepoint_detection:dataset
  seed: 20261129
  planted_truth:
  - id: changepoints
    kind: set
    description: planted changepoints = [120, 260]
  - id: tolerance_days
    kind: value
    description: planted tolerance_days = 5
  public:
  - name: UCI Household Electric Power Consumption
    url: https://archive.ics.uci.edu/dataset/235/individual+household+electric+power+consumption
    spdx: CC-BY-4.0
    attribution: Hebrail, G. & Berard, A. (2006). Individual Household Electric Power Consumption. UCI Machine Learning
      Repository. doi:10.24432/C58K54
questions:
- When did the conversion rate step down?
- Which day did machine 7's temperature baseline move?
- Did ticket volume change level after the release, and when exactly?
references:
- changepoints
- CUSUM
- robust statistics
---
## Use when

Something changed and the question is when: "When did throughput drop?", "Did the
defect rate step up after the line change, and on what day?". Not for isolated
spikes (`sensor_stream_anomalies`), not for a slow trend (`trend_decomposition`),
not for an effect with a known date and a control group (`difference_in_differences`).

## Clarify first

- The grain to aggregate to (readings per minute asked about days).
- Whether one series or one per machine/region is wanted.
- Any known intervention date, which becomes a hypothesis to confirm, not an input.

## Method

1. Regularise the series at the grain; mean per period.
2. Robust noise scale from the median absolute first difference.
3. Binary segmentation on the mean: split where squared error falls most, accept
   when the fall beats the BIC penalty, recurse; segments of at least 14 periods.
4. Before/after means per shift; a CUSUM of deviations from the overall mean for the chart.

## Statistical guards

See `checks`: minimum segment; stated penalty; shift sizes with every date;
provisional tail; detrend a sloping series first; the method's known blind spot.

## Report

Headline: "<measure> shifted on <date> from <before> to <after> (<delta>), and on
<date2> …" Series with shift lines, CUSUM, a segment table, caveats.
