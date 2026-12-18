---
id: S27
title: C# — Outbox Trace Context .NET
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
    path: standards/first-party/csharp/references/S27.cs.txt
    kind: code
implements:
  - A32
related:
  - C09
---
# C# — Outbox Trace Context .NET

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A32 · Async Trace Propagation](../architecture/A32-async-trace-propagation.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [S13 · Structured Logging with Serilog](S13-logging-serilog.md)
- [S25 · OpenTelemetry .NET](S25-opentelemetry-dotnet.md)

A .NET outbox publishes after the request scope ends.

## Implementation Rules

1. Capture propagation fields while the producer activity
   is current.
2. Commit those fields with the outbox record.
3. Extract them explicitly before creating the delivery
   activity.

## Good Example

A dispatcher wakes long after the originating request has
ended.
Use the stored trace context for that row and inject the
outgoing activity into broker headers.

[View C# example for S27](references/S27.cs.txt)

### Delayed outbox dispatch

#### Arrange

Persist two envelopes from different requests in one
batch.
End both producer activities before starting the
dispatcher.

#### Exercise the boundary

Process the envelopes in reverse order.
Replace the second trace header with invalid input and
repeat the run.

#### Inspect the outcome

The valid envelope retains its producer relationship.
The malformed envelope starts an independent activity
without inheriting the previous row's context.

### A32 · Async Trace Propagation

After restart the relay extracts the stored parent, starts
a producer span, injects its context and publishes.
The consumer extracts per delivery and restores the
previous context in a finally block.

Trace two consecutive messages on the same worker, one
with no parent.
Confirm that the second never inherits the first message's
context.

### Review against A32

Capture trace context at transaction staging time.
Persist only the allowed W3C carrier, not process objects
or arbitrary request headers.

Durable carriers preserve causality but add metadata.
Use links for batches with multiple parents.

### Regression check

Restart the relay, attach an ActivityListener and compare
trace IDs.
Repeat without a listener and verify delivery still
occurs.

## Anti-Pattern

Reading Activity.Current during a later relay cycle and
assuming it belongs to the original command.

## Verification

Dispatch two unrelated rows in one batch.
Compare trace IDs and verify that a malformed header
creates an independent trace without blocking delivery.
