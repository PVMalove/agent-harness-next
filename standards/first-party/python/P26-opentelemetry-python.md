---
id: P26
title: Python — OpenTelemetry
audience:
  - developer
  - code-review
languages:
  - python
technologies: [opentelemetry]
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P26.py.txt
    kind: code
implements:
  - A31
related:
  - C09
---
# Python — OpenTelemetry

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A31 · Distributed Tracing](../architecture/A31-distributed-tracing.md)
- [OB01 · OpenTelemetry Collector Backpressure and Loss](../architecture/observability/OB01-opentelemetry-collector-backpressure-and-loss.md)
- [OB02 · Trace Sampling and Distributed Collector Routing](../architecture/observability/OB02-trace-sampling-and-distributed-collector-routing.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)

A Python host exports spans over OTLP.

## Implementation Rules

1. Create a TracerProvider per host with a stable service.name.
2. Export over OTLP with bounded BatchSpanProcessor capacity and a
   finite shutdown flush.
3. Instrument FastAPI, HTTPX and SQLAlchemy once at composition.
4. Exclude probes or scrapes only according to the published telemetry
   policy.

## Good Example

An API span should own one outbound client span and the database work
for its request.
Instrument the async SQLAlchemy engine through its sync bridge.
Worker processes need the SDK without the HTTP stack.

[View Python example for P26](references/P26.py.txt)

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

### A31 · Distributed Tracing

Extract the incoming W3C parent before opening the server span.
Inject the outbound client span into the next request.
Exclude scrape paths and avoid double instrumentation by library and
middleware.

Inspect the tree for one server span per host, a single outbound call
span and the expected parent IDs.
Repeat with an invalid carrier and disabled collector.

### Review against A31

Instrument the incoming request, database operation and outgoing call at
one layer each.
Record a stable process resource name and low-cardinality span names.

More spans improve attribution but increase export volume and sampling
cost.

### Regression check

Disconnect the collector.
Check request latency stays bounded and restoring export produces one
server span per request.

## Anti-Pattern

Installing instrumentation on each request and exporting spans
synchronously.

## Verification

Use an in-memory exporter to count spans after repeated startup.
Stop the collector, saturate the queue and verify business requests
still complete.
Check that SQL parameters and credentials are absent.
