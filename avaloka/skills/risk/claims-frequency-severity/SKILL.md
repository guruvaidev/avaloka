---
name: claims-frequency-severity
version: '1.0'
status: ready
description: Model insurance claims as frequency and severity separately, with exposure as an offset, overdispersion
  checked, and the segments whose claims rose named with the counts and relative risks behind them.
domain: risk
level: data_science
editions:
- oss
- free
- professional
- enterprise
blogs:
- 87
roles:
  required:
  - role: measure
    hints:
    - claim_count
    - n_claims
    - claims
    - exposure
    - exposure_years
    - policy_years
    - earned_exposure
    - claim_amount
    - severity
    - incurred
    - paid
    many: true
  - role: dimension
    hints:
    - region
    - property_type
    - peril
    - cause
    - product
  optional:
  - role: unit_id
    hints:
    - policy_id
    - claim_id
  - role: timestamp
    hints:
    - accident_date
    - report_date
    - policy_year
steps:
- id: profile
  uses: recipe:profile
  lane: online
- id: segment_counts
  uses: sql:segment_counts
  params:
    claims_and_exposure_by:
    - region
    - peril
    compare: period_over_period
  lane: online
  query: "-- claim_count and exposure are the columns bound to {measure} (many); region and peril to {dimension}\
    \ (many)\nWITH by_period AS (\n  SELECT region, peril, {timestamp} AS period, sum(claim_count) AS claims, sum(exposure)\
    \ AS exposure\n  FROM t WHERE exposure > 0 GROUP BY 1, 2, 3\n)\nSELECT region, peril,\n       max(claims) FILTER\
    \ (WHERE period = (SELECT max(period) FROM by_period)) AS claims_now,\n       max(claims) FILTER (WHERE period\
    \ = (SELECT max(period) FROM by_period) - 1) AS claims_prior,\n       max(claims / exposure) FILTER (WHERE period\
    \ = (SELECT max(period) FROM by_period)) AS rate_now,\n       max(claims / exposure) FILTER (WHERE period =\
    \ (SELECT max(period) FROM by_period) - 1) AS rate_prior\nFROM by_period\nGROUP BY 1, 2\nHAVING rate_now > rate_prior\n\
    ORDER BY rate_now / rate_prior DESC\n"
  after:
  - profile
- id: frequency
  uses: primitive:statsmodels.GLM
  params:
    family: Poisson
    link: log
    offset: log_exposure
  lane: online
  after:
  - segment_counts
- id: overdispersion
  uses: primitive:statsmodels.families.NegativeBinomial
  params:
    when: pearson_chi2/df > 1.5
  lane: online
  after:
  - frequency
- id: severity
  uses: primitive:statsmodels.GLM
  params:
    family: Gamma
    link: log
    rows: claims_with_positive_amount
  lane: online
  after:
  - overdispersion
- id: pure_premium
  uses: sql:pure_premium
  params:
    formula: frequency * severity
    intervals: both
  lane: online
  query: "-- empirical pure premium per segment from the rows; the GLM steps refine both factors with intervals\n\
    -- claim_count and claim_amount are the columns bound to {measure} (many)\nWITH f AS (SELECT {dimension} AS\
    \ region, property_type, sum(claim_count) / sum(exposure) AS frequency\n           FROM t WHERE exposure > 0\
    \ GROUP BY 1, 2),\n     s AS (SELECT {dimension} AS region, property_type, sum(claim_amount) / sum(claim_count)\
    \ AS severity\n           FROM t WHERE claim_count > 0 GROUP BY 1, 2)\nSELECT f.region, f.property_type, f.frequency,\
    \ s.severity, f.frequency * s.severity AS pure_premium\nFROM f JOIN s USING (region, property_type)\nORDER BY\
    \ pure_premium DESC\n"
  after:
  - severity
checks:
- id: exposure_offset
  guard: Exposure enters the frequency model as log(exposure) with coefficient fixed at one, never as a covariate,
    so rates are per unit of exposure; rows with zero or missing exposure are excluded and counted. The severity
    model is fitted only on claims with a positive amount, with a Gamma family and log link; zero-amount and open
    claims are counted separately.
- id: overdispersion_check
  guard: The Poisson fit's Pearson chi-square over residual degrees of freedom is reported; above 1.5 the frequency
    model is refitted as negative binomial and the report says which model the intervals come from.
- id: outlier_share
  guard: Claims above the 99.5th percentile are capped for the severity fit, the cap and the number of capped claims
    are stated, and the uncapped mean is also reported.
- id: min_group_n
  guard: A factor level with fewer than 30 claims is merged into "other" before fitting and the merge is stated;
    relative risks are never reported for levels below that.
- id: effect_size_reported
  guard: Pure premium is frequency times severity and is reported with both component intervals, never as a single
    point.
- id: causal_wording
  guard: Relative risks describe which segments claim more, not why; the report says "claims are higher for", never
    that the segment causes claims.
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
  generator: avaloka.skills.datasets.claims_frequency_severity:dataset
  seed: 20261129
  planted_truth:
  - id: frequency_rr_north
    kind: value
    description: planted frequency_rr_north = 1.5
  - id: frequency_rr_flat
    kind: value
    description: planted frequency_rr_flat = 1.5
  - id: severity_ratio_water
    kind: value
    description: planted severity_ratio_water = 1.2
  - id: regions_with_rise
    kind: set
    description: planted regions_with_rise = ["North", "West"]
questions:
- Which regions had the rise in water-damage claims, and by how much per policy-year?
- Is claim frequency higher for flats than houses after allowing for exposure?
- What is the pure premium by region with intervals?
references:
- claims modelling
- GLM
- proportions
---
## Use when

A claims or underwriting question asks which segments claim more often, how much
claims cost, or why claims rose: "Water-damage claims are up — where?", "What is the
claim frequency for flats versus houses per policy-year?". Not for individual
suspicious claims (that is the deep `fraud` skill), not for general outliers (use
`univariate_outliers`).

## Clarify first

- The exposure column and its unit (policy-years, vehicle-years, earned months).
- Whether amounts are paid, incurred or reserved, and whether open claims count.
- The comparison period, when the question is about a rise.

## Method

1. `recipe:profile`; rows with no exposure set aside and counted.
2. Claims and exposure by region × peril for this period and the prior one, in SQL;
   regions whose claim rate rose are listed with counts.
3. Frequency: Poisson GLM, log link, log(exposure) offset, factors region and
   property type; Pearson χ²/df decides whether a negative binomial refit is needed.
4. Severity: Gamma GLM, log link, positive claims only, large losses capped at the
   99.5th percentile.
5. Pure premium per segment = fitted frequency × fitted severity, each with its interval.

## Statistical guards

See `checks`: offset not covariate; overdispersion decides the family; severity on
positive claims; large-loss cap stated; thin levels merged; pure premium with both
intervals; associational wording.

## Report

Headline: "Claim frequency is <rr>× (95% <lo>–<hi>) in <region> per policy-year;
water-damage severity is <ratio>× other perils; the rise is in <regions>." Segment
table, relative risks, severity ratios, a bar chart, and caveats (family used, cap,
merged levels, excluded rows).
