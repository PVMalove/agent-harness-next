---
id: A33
title: Metrics and Cardinality
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A16
---
# Metrics and Cardinality

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [OB04 · Latency Histograms and Fleet Percentiles](observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [A16 · Observability](A16-observability.md)

Metrics must remain affordable as traffic grows.

- [OB04 · Latency Histograms and Fleet Percentiles](observability/OB04-latency-histograms-and-fleet-percentiles.md)

## Normative Rules

1. Define a finite label vocabulary before registering a metric.
2. Use method, route template, status class and service.
3. Keep trace IDs, customer IDs, SQL text and raw paths out of
   labels.

## Boundary Constraints

Track pool checkout pressure, SQL failures, active requests and
message age alongside request duration.
Estimate series count as the product of label cardinalities and
histogram buckets.

## Example

```promql
sum by (route) (rate(http_requests_total{status=~"5.."}[5m]))
```

### Unbounded dimensions

#### Arrange

Send a fixed set of route and outcome combinations with many
distinct resource IDs.
Capture series counts before and after.

#### Exercise the boundary

Compare the route template to the raw request path in exported
attributes.
Check exception reasons for embedded free text.

#### Inspect the outcome

Series growth should follow the route and outcome combinations.
Move individual resource identifiers to logs or sampled spans.

### S26 · C# — Metrics with System.Diagnostics

Create instruments once per component.
Record duration in the declared unit and choose bounded tag
values.
Balance active counters in a finally block.

### P27 · Python — FastAPI Metrics with prometheus_client

Use one CollectorRegistry per process or test fixture.
Register an instrumentator or explicit collectors once.
Resolve the route template after dispatch.
Collapse unknown paths and normalize method and status labels.
Increment the in-flight gauge before work and decrement in
finally.

### C09 · Observability Checklist

Give each host a stable service name and one JSON log sink.
Bind request, actor and W3C context where available.
Emit request or cycle duration, outcomes and outstanding work.
Record message age and retries independently of HTTP success.

## Trade-offs

Coarse dimensions limit drill-down but keep series counts
predictable.

## Verification Signals

Restart one exporter while counting a fixed number of requests. Inspect the
rate across the reset and compare with the independent request count. Check
that ratios use the same label population on both sides.

Record the series count before and after random path parameters
and unmatched URLs.
Inspect failure and cancellation paths for gauges that never
decrement.

## Anti-Patterns

Labeling a histogram with the full URL.
