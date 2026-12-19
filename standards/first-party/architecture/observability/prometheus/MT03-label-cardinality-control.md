---
id: MT03
title: Prometheus Label Cardinality Control
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [prometheus]
tier: production
maturity: theory-only
evidence: []
related: [MT01, MT04]
---
# Prometheus Label Cardinality Control

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Bound active Prometheus series for a
service with variable routes and many
tenants.

### Related mechanisms

- [MT01 · Prometheus Recording Rules](MT01-prometheus-recording-rules.md)
- [MT04 · Prometheus Histogram Buckets and Quantiles](MT04-histogram-buckets-and-quantiles.md)

## Normative Rules

- Inventory each label domain.
- Replace raw paths with route
  templates.
- Keep request identifiers in traces or
  structured logs.

## Boundary Constraints

Each observed label combination creates
a series per metric.

Classic histogram buckets multiply that
cost.

Churn can exceed the steady active
count.

## Example

```text
count by (job) (http_requests_total)
topk(5, count by (route) (http_requests_total))
```

Twenty routes, four methods and five
status classes allow four hundred
combinations per instance before other
dimensions.

Compare the estimate with actual
traffic.

### Decision table

| Observation | Action |
| --- | --- |
| Series grow with request count | Inspect URL and identity labels |
| Series churn with deployments | Check instance and revision labels |

### Operational response

Locate the exporter introducing unknown
routes.

Aggregate at instrumentation time.

Avoid dropping a distinguishing label
when samples would collide.

## Trade-offs

Coarser labels reduce memory and storage
but move individual request diagnosis to
another signal.

## Verification Signals

Send thousands of unique path IDs
through one route.

Check series count stabilizes while the
request counter continues increasing.

### Technical reference

[Prometheus Label Cardinality Control — prometheus.io](https://prometheus.io/docs/practices/naming/)

## Anti-Patterns

Using a hashed user ID as a
low-cardinality label.
