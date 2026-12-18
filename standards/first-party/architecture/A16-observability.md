---
id: A16
title: Observability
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
  - A30
---
# Observability

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [OB01 · OpenTelemetry Collector Backpressure and Loss](observability/OB01-opentelemetry-collector-backpressure-and-loss.md)
- [OB02 · Trace Sampling and Distributed Collector Routing](observability/OB02-trace-sampling-and-distributed-collector-routing.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](observability/OB03-multiwindow-slo-burn-rate-alerts.md)
- [OB04 · Latency Histograms and Fleet Percentiles](observability/OB04-latency-histograms-and-fleet-percentiles.md)
- [A30 · Structured Logging and Correlation](A30-structured-logging-and-correlation.md)

A request spans multiple hosts.

## Normative Rules

1. Define one service name per process role.
2. Specify the log event, latency measurement, outcome counter and
   trace boundary for each user-visible operation and background
   delivery.

## Boundary Constraints

The API reports acceptance, the publisher reports commit-to-confirm
delay, and the consumer reports processing outcome.
A successful HTTP response alone says nothing about broker progress.

## Example

```json
{"service":"orders","event":"commit","trace_id":"3c42a01ff15340a585f41a138114fe42","duration_ms":17}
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

The route histogram shifts and the dependency span accounts for the
extra time.
No request ID appears as a metric label.

### S13 · C# — Structured Logging with Serilog

Use named message templates with stable property types.
Enrich the request scope once and dispose it at completion.
Pass exceptions through the exception parameter after checking
sensitive content.

### P13 · Python — JSON Logging with Context Variables

Configure logging once in each entry point before starting consumers.
Select JSON for deployed processes and opt into color only on a local
terminal.
Read ContextVar values when formatting a record.
Include the service, logger, level, request ID and active trace
identifiers.
Reset tokens in reverse binding order.

### C09 · Observability Checklist

Give each host a stable service name and one JSON log sink.
Bind request, actor and W3C context where available.
Emit request or cycle duration, outcomes and outstanding work.
Record message age and retries independently of HTTP success.

## Trade-offs

Sampling reduces cost but can omit rare failures.
Keep aggregate counters independent.

## Verification Signals

Stop delivery while the API remains healthy.
Find the oldest unsent event, distinguish a stuck publisher from a
slow consumer and follow one trace through the handoff.

## Anti-Patterns

Using a trace ID as a metric label.
