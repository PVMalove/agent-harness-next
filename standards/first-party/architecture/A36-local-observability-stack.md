---
id: A36
title: Local Observability Stack
audience:
  - architect
  - code-review
languages:
  - any
technologies: [lgtm]
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A16
---
# Local Observability Stack

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A16 · Observability](A16-observability.md)
- [LG01 · Loki Stream Label Cardinality](observability/loki/LG01-stream-label-cardinality.md)
- [OB01 · OpenTelemetry Collector Backpressure and Loss](observability/OB01-opentelemetry-collector-backpressure-and-loss.md)

Developers need local traces, metrics and logs.

## Normative Rules

1. Make observability a separate Compose overlay.
2. Route application telemetry to a collector, metrics to Prometheus,
   logs to Loki and traces to Tempo.
3. Provision data sources in Grafana.

## Boundary Constraints

Publish only the operator UI by default.
Use service DNS inside the network and separate storage prefixes.
Configure the Loki derived field to open the matching Tempo trace.

## Example

```sh
docker compose -f compose.yaml -f monitoring.yaml up -d
curl -fsS -H 'X-Request-ID: smoke-7' http://localhost:8080/orders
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

### S29 · C# — Observability Compose Overlay .NET

Attach the collector through an optional Compose overlay.
Use container DNS for exporter endpoints and match transport
protocols.
Keep local observability settings independent of production
credentials.

### P32 · Python — Observability Compose Overlay

Keep monitoring in a separate Compose overlay.
Configure the OTLP endpoint with service DNS, a compatible protocol
and JSON logging.
Register Prometheus scrape targets for the actual metrics ports.
Mount platform and service rules separately.

### C10 · Observability Smoke Recipe

Check collector, scrape target, log ingestion and trace data source
health first.
Record the relevant counter.
Issue one request with a known correlation ID and use the emitted
trace ID to locate its spans.
Wait for the next scrape before comparing counters.

## Trade-offs

An integrated stack reproduces correlation problems but increases
local memory use.

## Verification Signals

Start the base stack alone, then start the overlay.
Trigger one application operation and locate its log, span and counter
without copying a credential into the dashboard.

## Anti-Patterns

Indexing trace IDs as Loki labels.
