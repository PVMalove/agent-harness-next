---
id: S25
title: C# — OpenTelemetry .NET
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: [opentelemetry]
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S25.cs.txt
    kind: code
implements:
  - A31
related:
  - C09
---
# C# — OpenTelemetry .NET

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A31 · Distributed Tracing](../architecture/A31-distributed-tracing.md)
- [S13 · Structured Logging with Serilog](S13-logging-serilog.md)
- [S26 · Metrics with System.Diagnostics](S26-metrics-system-diagnostics.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)

An ASP.NET Core host exports OpenTelemetry spans.

## Implementation Rules

1. Set service identity on the telemetry resource.
2. Register the ActivitySource and Meter names emitted by
   application code.
3. Enable the appropriate host instrumentation and configure
   exporter shutdown.

## Good Example

A request starts a server span and makes a client call.
Add a business activity only around work that would otherwise
remain invisible.
Avoid a second manual HTTP span.

[View C# example for S25](references/S25.cs.txt)

### Broken trace chain

#### Arrange

Collect a sampled request across two hosts and identify the
outbound client span and receiving server span.

#### Exercise the boundary

Remove propagation at one boundary.
Compare the receiving parent ID against the sender while keeping
the request ID constant.

#### Inspect the outcome

Repair the missing injection or extraction point.
A shared log identifier alone cannot establish a valid parent
relationship.

### A31 · Distributed Tracing

Extract the incoming W3C parent before opening the server span.
Inject the outbound client span into the next request.
Exclude scrape paths and avoid double instrumentation by library
and middleware.

Inspect the tree for one server span per host, a single outbound
call span and the expected parent IDs.
Repeat with an invalid carrier and disabled collector.

### Review against A31

Instrument the incoming request, database operation and outgoing
call at one layer each.
Record a stable process resource name and low-cardinality span
names.

More spans improve attribution but increase export volume and
sampling cost.

### Regression check

Issue one HTTP request that queries PostgreSQL and calls a
client.
Verify parentage, service name and bounded response time with
the collector offline.

## Anti-Pattern

Starting a second provider per HTTP request or exporting a span
on every scrape.

## Verification

Export a sampled trace to a test collector.
Compare parent IDs and service names and confirm requests still
complete when export fails.
