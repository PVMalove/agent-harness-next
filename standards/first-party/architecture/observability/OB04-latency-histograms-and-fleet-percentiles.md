---
id: OB04
title: Latency Histograms and Fleet Percentiles
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: theory-only
evidence: []
related:
  - A33
---
# Latency Histograms and Fleet Percentiles

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A33 · Metrics and Cardinality](../A33-metrics-and-cardinality.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](OB03-multiwindow-slo-burn-rate-alerts.md)
- [T04 · ClickHouse MergeTree Layout and Insert Batching](../technologies/T04-clickhouse-mergetree-layout-and-insert-batching.md)

Replicas expose request latency and the service needs
a fleet-level percentile and the fraction of requests
inside a latency objective.
This example uses Prometheus classic histograms.

## Normative Rules

- The instrument owner must choose a consistent unit
  and bucket layout across aggregated replicas.
- Include a boundary at the exact service objective
  when calculating a threshold ratio.
- Apply rate to individual counter series before
  summing.
- Preserve the le label when aggregating classic
  buckets.

## Boundary Constraints

Quantiles computed by individual processes cannot be
averaged into a fleet percentile.
Histogram quantiles interpolate inside buckets.
Threshold compliance can use cumulative counts
directly when the boundary exists.
Decide how failures and cancellations enter the
eligible population.

## Example

```promql
histogram_quantile(0.99,
  sum by (service, le) (
    rate(http_request_duration_seconds_bucket[5m])
  )
)
```

For a 300 millisecond objective, divide the summed
rate of the bucket with le equal to 0.3 by the summed
count rate for the same population.
Inspect the actual exported boundary labels.
Keep numerator and denominator windows identical.

### Failure exercise

Send 990 fast requests through one instance and ten
slow requests through another.
Use a known latency distribution on each side of the
objective.
Restart one instance during the next interval and
check counter resets.

### Recovery and acceptance

Compare the observed threshold ratio with the known
990 of 1000 under the controlled workload.
Use sufficiently long observation windows around
scrapes.
If percentile error is too large, add boundaries near
the decision point and roll out a compatible metric
revision.

| Condition | Choice |
| --- | --- |
| Aggregate across replicas | Compatible histogram |
| Local precomputed quantile | Summary |
| Adaptive bucket resolution | Supported native histogram |

## Trade-offs

More buckets improve resolution in selected ranges but
multiply series count across label combinations.
Native histograms have different query and storage
behavior.
Check backend support before changing instrument type.

## Verification Signals

- Inspect bucket monotonicity, the positive infinity
  bucket and the count series.
- Compare aggregated results with an independent
  request log.
- Test an empty interval, a missing replica and a
  mixed-version rollout.

### Technical reference

[Latency Histograms and Fleet Percentiles — source documentation](https://prometheus.io/docs/practices/histograms/)

## Anti-Patterns

- Averaging p99 values across hosts.
- Dropping le before histogram_quantile or dividing a
  successful-request bucket by an unrelated
  all-request count.
