---
name: seasonality-detection
version: '1.0'
status: ready
description: Decide whether a series has a repeating cycle and at what period, requiring the periodogram peak and
  the autocorrelation to agree and at least three full cycles before a season is claimed.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 37
- 45
roles:
  required:
  - role: measure
    hints:
    - visits
    - orders
    - calls
    - sales
    - traffic
  - role: timestamp
    hints:
    - date
    - day
    - week
    - ts
  optional:
  - role: dimension
    hints:
    - store
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: regularise
  uses: sql:regularise
  params:
    aggregate: sum
    by: period
  lane: online
  query: 'SELECT date_trunc(''day'', {timestamp}) AS period, sum({measure}) AS value

    FROM t GROUP BY 1 ORDER BY 1

    '
  after:
  - profile
- id: periodogram
  uses: primitive:scipy.signal.periodogram
  params:
    detrend: linear
  lane: online
  after:
  - regularise
- id: acf
  uses: primitive:statsmodels.tsa.stattools.acf
  params:
    nlags: n_over_3
    band: 0.95
  lane: online
  after:
  - periodogram
checks:
- id: seasonality_detected
  guard: A period is claimable only when the series holds at least three full cycles of it; longer candidate periods
    are listed as untestable, never as absent. An ACF lag counts as a peak only above the 95% band (1.96/√n) and
    only as a local maximum. Peaks at integer fractions of the dominant period are reported as harmonics, not as
    separate seasons.
- id: robustness_cross_check
  guard: The periodogram peak and the first ACF peak must agree within one lag; disagreement reports both candidates
    and no dominant period.
- id: stationarity
  guard: The series is detrended before the periodogram so a trend is not read as a very long period.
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
  generator: avaloka.skills.datasets.seasonality_detection:dataset
  seed: 20261129
  planted_truth:
  - id: dominant_period
    kind: value
    description: planted dominant_period = 7
  - id: yearly_claimed
    kind: label
    description: planted yearly_claimed = false
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Is there a day-of-week pattern in orders?
- Does support volume have a monthly cycle?
- Can we tell yet whether sales are seasonal by year?
references:
- seasonality
- autocorrelation
---
## Use when

Before any period-over-period comparison or forecast: "Is there a weekly pattern
in visits?", "Do calls follow a monthly cycle?". The answer feeds
`yoy_seasonal_comparison`, `trend_decomposition` and `forecast_with_intervals`.
Not for finding a one-off shift (`changepoint_detection`).

## Clarify first

- The grain of the rows and whether to aggregate (hourly rows, daily question).
- Whether the span is long enough for the cycle in mind (a year needs three years).

## Method

1. Regular series at the grain; linear detrend.
2. Periodogram; the peak among periods with at least three cycles in the span.
3. ACF to n/3 lags; first local maximum above the 95% band.
4. Dominant period only when both agree within one lag; harmonics labelled.

## Statistical guards

See `checks`: three cycles; 95% band; two methods must agree; detrend first;
harmonics are not extra seasons.

## Report

Headline: "<measure> repeats every <p> <grain>s (<cycles> cycles observed); no
other period is claimable at this span." Periodogram, ACF with band, candidate table
(period, cycles, testable?), caveats.
