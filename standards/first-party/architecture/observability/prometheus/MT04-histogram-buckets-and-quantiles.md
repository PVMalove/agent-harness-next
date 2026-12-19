---
id: MT04
title: Prometheus Histogram Buckets and Quantiles
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [prometheus]
tier: production
maturity: theory-only
evidence: []
related: [MT01, OB04]
---
# Prometheus Histogram Buckets and Quantiles

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Estimate a fleet percentile from classic
Prometheus latency histograms.

### Related mechanisms

- [MT01 · Prometheus Recording Rules](MT01-prometheus-recording-rules.md)
- [OB04 · Latency Histograms and Fleet Percentiles](../OB04-latency-histograms-and-fleet-percentiles.md)

## Normative Rules

- Use compatible bucket boundaries across
  replicas.
- Apply rate before aggregation.
- Retain le and every required grouping
  dimension.

## Boundary Constraints

The estimated quantile depends on observations
inside a bucket.

Sparse traffic and wide buckets reduce
precision.

A missing series cannot establish zero
latency.

## Example

```text
histogram_quantile(0.95,
  sum by (job, le) (
    rate(http_request_duration_seconds_bucket[5m])
  )
)
```

For a 300 ms objective add a bucket at 0.3
seconds.

Compare the fraction at or below that boundary
with the interpolated percentile during a
mixed rollout.

### Decision table

| Observation | Action |
| --- | --- |
| Objective aligns with a bucket | Measure the cumulative share |
| Objective lies inside a wide bucket | Add a boundary before relying on estimates |

### Operational response

Check bucket coverage and request counts.

Investigate replicas with a different schema
before combining their rates.

## Trade-offs

Narrow buckets improve resolution near a
target but add time series for every label
combination.

## Verification Signals

Replay known durations on two replicas with
unequal traffic.

Compare the merged estimate with the measured
distribution.

### Technical reference

[Prometheus Histogram Buckets and Quantiles — prometheus.io](https://prometheus.io/docs/practices/histograms/)

## Anti-Patterns

Averaging per-instance p95 values or removing
le before aggregation.
