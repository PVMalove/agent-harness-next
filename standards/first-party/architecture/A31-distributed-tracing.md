---
id: A31
title: Distributed Tracing
audience:
  - architect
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
related:
  - A32
---
# Distributed Tracing

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [OB02 · Trace Sampling and Distributed Collector Routing](observability/OB02-trace-sampling-and-distributed-collector-routing.md)
- [OB01 · OpenTelemetry Collector Backpressure and Loss](observability/OB01-opentelemetry-collector-backpressure-and-loss.md)
- [A32 · Async Trace Propagation](A32-async-trace-propagation.md)

An HTTP or RPC operation calls another service.

- [OB02 · Trace Sampling and Distributed Collector Routing](observability/OB02-trace-sampling-and-distributed-collector-routing.md)

## Normative Rules

1. Instrument the incoming request, database operation and outgoing call
   at one layer each.
2. Record a stable process resource name and low-cardinality span names.

## Boundary Constraints

Extract the incoming W3C parent before opening the server span.
Inject the outbound client span into the next request.
Exclude scrape paths and avoid double instrumentation by library and
middleware.

## Example

```http
GET /orders/7 HTTP/1.1
Host: orders.internal
traceparent: 00-3c42a01ff15340a585f41a138114fe42-5ffae124125f052a-01
```

### Broken trace chain

#### Arrange

Collect a sampled request across two hosts and identify the outbound
client span and receiving server span.

#### Exercise the boundary

Remove propagation at one boundary.
Compare the receiving parent ID against the sender while keeping the
request ID constant.

#### Inspect the outcome

Repair the missing injection or extraction point.
A shared log identifier alone cannot establish a valid parent
relationship.

### S25 · C# — OpenTelemetry .NET

Set service identity on the telemetry resource.
Register the ActivitySource and Meter names emitted by application code.
Enable the appropriate host instrumentation and configure exporter
shutdown.

### P26 · Python — OpenTelemetry

Create a TracerProvider per host with a stable service.name.
Export over OTLP with bounded BatchSpanProcessor capacity and a finite
shutdown flush.
Instrument FastAPI, HTTPX and SQLAlchemy once at composition.
Exclude probes or scrapes only according to the published telemetry
policy.

### A32 · Async Trace Propagation

After restart the relay extracts the stored parent, starts a producer
span, injects its context and publishes.
The consumer extracts per delivery and restores the previous context in
a finally block.

Trace two consecutive messages on the same worker, one with no parent.
Confirm that the second never inherits the first message's context.

## Trade-offs

More spans improve attribution but increase export volume and sampling
cost.

## Verification Signals

Inspect the tree for one server span per host, a single outbound call
span and the expected parent IDs.
Repeat with an invalid carrier and disabled collector.

## Anti-Patterns

Using a random service name for each request.
