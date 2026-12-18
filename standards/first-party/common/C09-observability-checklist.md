---
id: C09
title: Observability Checklist
audience:
  - architect
  - developer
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
implements:
  - A16
  - A32
  - A33
---
# Observability Checklist

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [OB01 · OpenTelemetry Collector Backpressure and Loss](../architecture/observability/OB01-opentelemetry-collector-backpressure-and-loss.md)
- [OB02 · Trace Sampling and Distributed Collector Routing](../architecture/observability/OB02-trace-sampling-and-distributed-collector-routing.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](../architecture/observability/OB03-multiwindow-slo-burn-rate-alerts.md)
- [OB04 · Latency Histograms and Fleet Percentiles](../architecture/observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [A16 · Observability](../architecture/A16-observability.md)
- [A32 · Async Trace Propagation](../architecture/A32-async-trace-propagation.md)
- [A33 · Metrics and Cardinality](../architecture/A33-metrics-and-cardinality.md)

Add signals for a new endpoint, worker, consumer or outbox
publisher.

## Implementation Rules

1. Give each host a stable service name and one JSON log sink.
2. Bind request, actor and W3C context where available.
3. Emit request or cycle duration, outcomes and outstanding work.
4. Record message age and retries independently of HTTP success.

## Good Example

An HTTP request records route and status.
Its relay exposes oldest pending age and attempts.
A consumer logs trace_id and delivery outcome and tracks backlog.
A worker reports last successful cycle.

```promql
sum by (service) (rate(delivery_failures_total[5m]))
max by (service) (outbox_oldest_pending_seconds)
```

### Diagnosing a slow request

#### Arrange

Tag a test request with a known correlation ID and capture the
baseline latency distribution for its route.

#### Exercise the boundary

Delay one downstream call without changing the response.
Follow the slow trace to the dependency and locate the matching
completion log.

#### Inspect the outcome

The route histogram shifts and the dependency span accounts for
the extra time.
No request ID appears as a metric label.

### A16 · Observability

The API reports acceptance, the publisher reports
commit-to-confirm delay, and the consumer reports processing
outcome.
A successful HTTP response alone says nothing about broker
progress.

Stop delivery while the API remains healthy.
Find the oldest unsent event, distinguish a stuck publisher from a
slow consumer and follow one trace through the handoff.

### A32 · Async Trace Propagation

After restart the relay extracts the stored parent, starts a
producer span, injects its context and publishes.
The consumer extracts per delivery and restores the previous
context in a finally block.

Trace two consecutive messages on the same worker, one with no
parent.
Confirm that the second never inherits the first message's
context.

## Anti-Pattern

A green process gauge conceals an outbox that has stopped
draining.

## Verification

Send one request that produces a message.
Follow the trace across process boundaries, check worker error and
backlog counters and verify no user, request, message or tenant ID
appears as an unbounded label.
