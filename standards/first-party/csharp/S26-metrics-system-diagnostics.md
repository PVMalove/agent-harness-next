---
id: S26
title: C# — Metrics with System.Diagnostics
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S26.cs.txt
    kind: code
implements:
  - A33
related:
  - C09
---
# C# — Metrics with System.Diagnostics

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A33 · Metrics and Cardinality](../architecture/A33-metrics-and-cardinality.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [S13 · Structured Logging with Serilog](S13-logging-serilog.md)
- [S25 · OpenTelemetry .NET](S25-opentelemetry-dotnet.md)

A host emits System.Diagnostics.Metrics measurements.

## Implementation Rules

1. Create instruments once per component.
2. Record duration in the declared unit and choose bounded tag
   values.
3. Balance active counters in a finally block.

## Good Example

Start the timer before dispatch and classify the result when
the handler completes.
A cancellation must decrement the active count even if the
handler never returns a response.

[View C# example for S26](references/S26.cs.txt)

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

Series growth should follow the route and outcome
combinations.
Move individual resource identifiers to logs or sampled spans.

### A33 · Metrics and Cardinality

Track pool checkout pressure, SQL failures, active requests
and message age alongside request duration.
Estimate series count as the product of label cardinalities
and histogram buckets.

Record the series count before and after random path
parameters and unmatched URLs.
Inspect failure and cancellation paths for gauges that never
decrement.

### Review against A33

Define a finite label vocabulary before registering a metric.
Use method, route template, status class and service.
Keep trace IDs, customer IDs, SQL text and raw paths out of
labels.

Coarse dimensions limit drill-down but keep series counts
predictable.

### Regression check

Collect a scrape after many order IDs.
Check one histogram family and no IDs, SQL strings or
exception messages in dimensions.

## Anti-Pattern

Creating a meter or metric name for each customer.

## Verification

Attach a MeterListener and exercise success, rejection and
cancellation.
Check observation counts and verify that unique IDs do not
create additional series.
