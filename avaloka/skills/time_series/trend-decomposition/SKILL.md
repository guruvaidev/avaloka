---
name: trend-decomposition
version: '1.0'
status: ready
description: Split a time series into trend, seasonal and remainder components, with the seasonal period taken from
  the autocorrelation rather than assumed, so a growth figure is read net of the season.
domain: time_series
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 30
- 45
roles:
  required:
  - role: measure
    hints:
    - orders
    - revenue
    - units
    - visits
    - pipeline_value
  - role: timestamp
    hints:
    - date
    - month
    - week
    - period
  optional:
  - role: dimension
    hints:
    - region
    - sku
    - channel
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: trend
  uses: recipe:trend
  params:
    grain: inferred
  lane: online
  after:
  - profile
- id: period
  uses: primitive:statsmodels.tsa.stattools.acf
  params:
    nlags: half_the_series
    band: 0.95
  lane: online
  after:
  - trend
- id: stl
  uses: primitive:statsmodels.tsa.seasonal.STL
  params:
    robust: true
  lane: online
  after:
  - period
- id: slope
  uses: primitive:numpy.polyfit
  params:
    deg: 1
    true: trend_component
  lane: online
  after:
  - stl
checks:
- id: seasonality_detected
  guard: STL runs only when the series holds at least two full seasonal cycles at the detected period; otherwise
    the trend is reported without a seasonal component and the report says why. The seasonal period is the first
    significant local maximum of the detrended ACF above the 95% band; it is never taken from the grain name alone.
    Seasonal strength (1 − var(remainder) / var(seasonal + remainder)) accompanies every claim that a season exists;
    under 0.3 the season is not reported as a finding.
- id: incomplete_period_excluded
  guard: A last period with fewer rows than the median per period is excluded before decomposition and listed in
    the caveats.
- id: period_completeness
  guard: Missing periods are reported (period_gap_audit) and filled by linear interpolation only when fewer than
    5% of periods are missing; more is a refusal.
- id: stationarity
  guard: The growth figure is the slope of the trend component, never of the raw series, and is given per period
    with its units.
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
  generator: avaloka.skills.datasets.trend_decomposition:dataset
  seed: 20261129
  planted_truth:
  - id: slope_per_month
    kind: value
    description: planted slope_per_month = 1.5
  - id: seasonal_period
    kind: value
    description: planted seasonal_period = 12
  - id: seasonal_strength_above
    kind: value
    description: planted seasonal_strength_above = 0.6
  public:
  - name: UCI Bike Sharing
    url: https://archive.ics.uci.edu/dataset/275/bike+sharing+dataset
    spdx: CC-BY-4.0
    attribution: Fanaee-T, H. (2013). Bike Sharing. UCI Machine Learning Repository. doi:10.24432/C5W894
questions:
- Is weekly pipeline growing once the quarter-end pattern is removed?
- What is the monthly trend in orders net of the December peak?
- How strong is the seasonality in store visits?
references:
- time-series decomposition
- STL
- autocorrelation
- seasonality
---
## Use when

The question is about an underlying direction in a seasonal series: "Are orders
really growing or is it just the season?", "What is the trend in weekly pipeline
once the quarter-end spikes are removed?". Not for a point forecast (use
`forecast_with_intervals`), not for a sudden shift (use `changepoint_detection`),
not for one SKU among thousands with a demand pipeline (the deep `demand_forecast` skill).

## Clarify first

- Which column is the measure, when several numeric columns fit.
- The grain, if dates are not already regular (daily rows asked about monthly trend).
- Whether the series should be summed or averaged per period.

## Method

1. `recipe:profile`, then `recipe:trend` for the regular series and its gate outcomes.
2. Detrend with a straight line; take the ACF; the first significant local maximum
   above the 95% band is the seasonal period.
3. STL (robust) at that period when at least two cycles exist.
4. Slope of the trend component by least squares, per period.
5. Seasonal strength and the seasonal indices per position in the cycle.

## Statistical guards

The `checks` list is the contract: two full cycles before STL; period from the
ACF, not the calendar; incomplete last period excluded; gaps reported first;
seasonal strength beside every seasonal claim; slope read from the trend component.

## Report

Headline: "<measure> trends <slope> per <grain> after removing a <period>-period
season (strength <s>)." Component chart (observed, trend, seasonal, remainder),
seasonal index table, the slope figure, caveats (cycles available, periods dropped).
