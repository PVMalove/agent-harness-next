---
id: A30
title: Structured Logging and Correlation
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
  - A31
---
# Structured Logging and Correlation

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A31 · Distributed Tracing](A31-distributed-tracing.md)

Operators trace a request through logs from several processes.

## Normative Rules

1. Configure one structured sink per host.
2. Include timestamp, level, logger, message, service, request ID,
   trace ID and span ID when available.
3. Derive actor fields from verified identity only.

## Boundary Constraints

Bind context before the first access event and clear it on every exit.
Keep exception details inside protected logs.
In production limit EF database command logging to Warning to avoid
SQL noise and allocations.

## Example

```json
{"timestamp":"2026-01-01T12:00:00Z","level":"INFO","logger":"orders","service":"api","message":"accepted","request_id":"r7","trace_id":"3c42a01ff15340a585f41a138114fe42","span_id":"5ffae124125f052a"}
```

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

### S24 · C# — ASP.NET Core Request Context

Install request context before code that consumes it.
Validate incoming correlation values and derive the actor from the
authenticated principal.
Dispose logging scopes when the pipeline unwinds.

## Trade-offs

Structured fields increase storage but support precise incident
queries.

## Verification Signals

Issue two overlapping requests and one background operation.
Check each event has the correct correlation fields and no credential,
raw token or unrelated actor.

## Anti-Patterns

Embedding the only correlation key in free text.
