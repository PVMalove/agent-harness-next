---
id: C10
title: Observability Smoke Recipe
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A16
  - A36
---
# Observability Smoke Recipe

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A16 · Observability](../architecture/A16-observability.md)
- [A36 · Local Observability Stack](../architecture/A36-local-observability-stack.md)

Prove that a local monitoring overlay collects fresh evidence from a
real request.

## Implementation Rules

1. Check collector, scrape target, log ingestion and trace data source
   health first.
2. Record the relevant counter.
3. Issue one request with a known correlation ID and use the emitted
   trace ID to locate its spans.
4. Wait for the next scrape before comparing counters.

## Good Example

Call GET /orders/42 with a test request ID.
Use the log trace_id to find the server and database spans.
Look for the /orders/{id} series.

```sh
curl -fsS -H 'X-Request-ID: smoke-42' http://localhost:8080/orders/42
curl -fsS http://localhost:8080/metrics | grep http_requests_total
```

### Missing local telemetry

#### Arrange

Start the application and collector on the same development network.
Send a request with a known trace ID.

#### Exercise the boundary

Check exporter address, receiver protocol and backend ingestion in
order.
Query the backend directly before changing a dashboard.

#### Inspect the outcome

Restore one broken hop and repeat with a fresh ID.
Confirm that disabling the overlay leaves the application usable.

### A16 · Observability

The API reports acceptance, the publisher reports commit-to-confirm
delay, and the consumer reports processing outcome.
A successful HTTP response alone says nothing about broker progress.

Stop delivery while the API remains healthy.
Find the oldest unsent event, distinguish a stuck publisher from a slow
consumer and follow one trace through the handoff.

### A36 · Local Observability Stack

Publish only the operator UI by default.
Use service DNS inside the network and separate storage prefixes.
Configure the Loki derived field to open the matching Tempo trace.

Start the base stack alone, then start the overlay.
Trigger one application operation and locate its log, span and counter
without copying a credential into the dashboard.

### Review against A16

Define one service name per process role.
Specify the log event, latency measurement, outcome counter and trace
boundary for each user-visible operation and background delivery.

Sampling reduces cost but can omit rare failures.
Keep aggregate counters independent.

## Anti-Pattern

Searching metrics for a per-request identifier or accepting a dashboard
with cached values.

## Verification

Repeat with a controlled error.
If a signal is missing, isolate emission, export, ingestion and
dashboard filters in that order.
Verify the application still starts with monitoring disabled.
