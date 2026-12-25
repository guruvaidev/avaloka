---
name: campaign-pacing
version: '1.0'
status: ready
description: Tell which campaigns will exhaust their budget early or leave it unspent, by comparing spend-to-date
  with the declared pacing curve and projecting end-of-flight spend.
domain: adtech
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 16
- 33
roles:
  required:
  - role: unit_id
    hints:
    - campaign_id
    - line_item_id
    - insertion_order
  - role: timestamp
    hints:
    - date
    - day
    - delivery_date
  - role: measure
    hints:
    - spend
    - cost
    - delivered_spend
    - media_cost
  optional:
  - role: dimension
    hints:
    - pacing_curve
    - curve
    - pacing_type
    - advertiser
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: spend_to_date
  uses: sql:spend_to_date
  params:
    aggregate: sum
    by:
    - id
    exclude: partial_current_day
  lane: online
  query: "-- $as_of: the partial current day; only complete days count\nSELECT {unit_id}, sum({measure}) AS spend_to_date,\n\
    \       count(DISTINCT CAST({timestamp} AS DATE)) AS delivery_days\nFROM t WHERE CAST({timestamp} AS DATE) <\
    \ $as_of\nGROUP BY 1\n"
  after:
  - profile
- id: expected_curve
  uses: sql:expected_curve
  params:
    curves:
    - linear
    - front_loaded
    front_load_factor: 1.5
  lane: online
  query: "WITH c AS (\n  SELECT {unit_id}, any_value(budget) AS budget, any_value(flight_start) AS flight_start,\n\
    \         any_value(flight_end) AS flight_end,\n         datediff('day', any_value(flight_start), $as_of) AS\
    \ elapsed,\n         datediff('day', any_value(flight_start), any_value(flight_end)) + 1 AS flight_days\n  FROM\
    \ t GROUP BY 1)\nSELECT {unit_id}, budget,\n       budget * least(1.0, elapsed * 1.0 / flight_days) AS expected_linear,\n\
    \       budget * least(1.0, $front_load_factor * elapsed / flight_days) AS expected_front_loaded\nFROM c\n"
  after:
  - spend_to_date
- id: projection
  uses: primitive:numpy.polyfit
  params:
    degree: 1
    window_days: 7
  lane: online
  after:
  - expected_curve
- id: flags
  uses: sql:flags
  params:
    band_pct: 10
    min_delivery_days: 3
  lane: online
  query: "WITH c AS (\n  SELECT {unit_id}, any_value(budget) AS budget,\n         sum({measure}) FILTER (WHERE CAST({timestamp}\
    \ AS DATE) < $as_of) AS spend_to_date,\n         count(DISTINCT CAST({timestamp} AS DATE)) FILTER (WHERE CAST({timestamp}\
    \ AS DATE) < $as_of) AS delivery_days,\n         sum({measure}) FILTER (WHERE CAST({timestamp} AS DATE) >= $as_of\
    \ - INTERVAL 7 DAY\n                                  AND CAST({timestamp} AS DATE) < $as_of) / 7.0 AS run_rate,\n\
    \         datediff('day', $as_of, any_value(flight_end)) + 1 AS remaining_days\n  FROM t GROUP BY 1)\nSELECT\
    \ {unit_id}, spend_to_date, run_rate,\n       spend_to_date + run_rate * remaining_days AS projected_spend,\n\
    \       (budget - spend_to_date) / nullif(run_rate, 0) AS days_to_exhaustion,\n       CASE WHEN delivery_days\
    \ < $min_delivery_days THEN 'too_early'\n            WHEN spend_to_date + run_rate * remaining_days > budget\
    \ * (1 + $band_pct / 100.0) THEN 'over_pacing'\n            WHEN spend_to_date + run_rate * remaining_days <\
    \ budget * (1 - $band_pct / 100.0) THEN 'under_pacing'\n            ELSE 'on_pace' END AS flag\nFROM c\n"
  after:
  - projection
checks:
- id: pacing_window
  guard: Every campaign needs a start, an end and a budget; a campaign missing any of the three is listed as unassessable,
    never flagged. The current (incomplete) day is excluded from spend-to-date and from the projection window, and
    the report says which day that is. Expected spend follows the campaign's declared pacing curve (linear or front-loaded);
    linear is a fallback that is disclosed, not a default silently applied. A campaign with fewer than three complete
    delivery days is reported as too early to assess, not as under- or over-pacing. The run-rate projection uses
    the last seven complete days; a campaign with fewer uses all its complete days and the window is stated per
    campaign.
- id: contamination_bound
  guard: A campaign is over-pacing only when the projected end-of-flight spend exceeds the budget by more than the
    band (default 10%), and under-pacing only when it falls short by more than the band.
outputs:
- metric
- table
- chart
- report_section
swarm:
  lanes:
  - online
  min_lanes: 1
  essential:
  - online
  merge: union
dataset:
  generator: avaloka.skills.datasets.campaign_pacing:dataset
  seed: 20261129
  planted_truth:
  - id: over_pacing
    kind: value
    description: planted over_pacing = 6
  - id: under_pacing
    kind: value
    description: planted under_pacing = 5
  - id: earliest_exhaustion
    kind: label
    description: planted earliest_exhaustion = "C07"
questions:
- Which campaigns are going to run out of money before the 30th?
- Are any of the Q4 line items behind plan by more than ten percent?
- When does campaign C07 exhaust its budget at the current run rate?
references:
- forecast accuracy
- period comparison
---
## Use when

The question is about budget delivery against a flight: "Which campaigns will run out
of budget before the end of the month?", "Who is under-delivering against plan?". The
unit is a campaign (or line item) with a start, an end and a budget, and the data is
daily spend. Not for matching supply to demand or estimating floor prices across
placements: that is `adtech_supply_demand`. Not for forecasting a metric with
seasonality (use `forecast_with_intervals`).

## Clarify first

- Which column is spend when both media cost and total cost exist.
- The pacing curve per campaign if the data does not carry one; linear is used and said.
- Whether the budget is for the whole flight or per period (monthly caps).

## Method

1. `recipe:profile` for roles and the date range; the current day is dropped.
2. Spend-to-date per campaign over complete days.
3. Expected spend-to-date from the declared curve: linear = budget × elapsed/flight;
   front-loaded = budget × min(1, 1.5 × elapsed/flight) scaled so the curve ends at budget.
4. Run rate from the last seven complete days (least-squares slope of cumulative spend);
   projected end-of-flight spend = spend-to-date + run rate × remaining days; days to
   exhaustion = (budget − spend-to-date) / run rate.
5. Flag over-pacing when projected spend > budget × 1.10, under-pacing when < budget × 0.90,
   too early when fewer than three complete days.

## Statistical guards

The `checks` list is the contract: flight dates and budget required; partial day out;
the declared curve, not a silent linear; three days minimum; a ±10% band before any flag;
the projection window stated per campaign.

## Report

Headline: "<k> campaigns will exhaust budget before flight end (earliest <id> on <date>);
<m> are under-pacing by more than 10%." Then the per-campaign table (spend, expected,
projected, days to exhaustion, flag), a spend-vs-expected chart for the flagged ones, and
caveats (campaigns too early, missing flight data, the curve assumed).
