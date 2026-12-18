---
id: S13
title: C# — Structured Logging with Serilog
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S13.cs.txt
    kind: code
implements:
  - A16
  - A30
related:
  - C09
---
# C# — Structured Logging with Serilog

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A16 · Observability](../architecture/A16-observability.md)
- [A30 · Structured Logging and Correlation](../architecture/A30-structured-logging-and-correlation.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [S25 · OpenTelemetry .NET](S25-opentelemetry-dotnet.md)

Serilog emits logs from ASP.NET Core and workers.

## Implementation Rules

1. Use named message templates with stable property types.
2. Enrich the request scope once and dispose it at completion.
3. Pass exceptions through the exception parameter after checking
   sensitive content.

## Good Example

A rejected reservation records a reason code and operation ID.
Retain the template for grouping and keep customer notes out of
serialized properties.

[View C# example for S13](references/S13.cs.txt)

### Overlapping request logs

#### Arrange

Run two requests with distinct context values on the same worker.
Delay the first after authentication.

#### Exercise the boundary

Complete the second with an exception and resume the first.
Capture structured records rather than rendered console strings.

#### Inspect the outcome

Group by correlation ID.
Each group has the expected actor and completion status and neither
contains credentials or the other request's fields.

### A16 · Observability

The API reports acceptance, the publisher reports commit-to-confirm
delay, and the consumer reports processing outcome.
A successful HTTP response alone says nothing about broker progress.

Stop delivery while the API remains healthy.
Find the oldest unsent event, distinguish a stuck publisher from a
slow consumer and follow one trace through the handoff.

### A30 · Structured Logging and Correlation

Bind context before the first access event and clear it on every
exit.
Keep exception details inside protected logs.
In production limit EF database command logging to Warning to avoid
SQL noise and allocations.

Issue two overlapping requests and one background operation.
Check each event has the correct correlation fields and no
credential, raw token or unrelated actor.

### Review against A16

Define one service name per process role.
Specify the log event, latency measurement, outcome counter and
trace boundary for each user-visible operation and background
delivery.

Sampling reduces cost but can omit rare failures.
Keep aggregate counters independent.

## Anti-Pattern

Interpolating a complete request body into a log message.

## Verification

Inspect the emitted JSON from two overlapping requests.
Confirm distinct correlation fields, numeric durations and a single
terminal record per request.
