---
id: S24
title: C# — ASP.NET Core Request Context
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
    path: standards/first-party/csharp/references/S24.cs.txt
    kind: code
implements:
  - A30
related:
  - C09
---
# C# — ASP.NET Core Request Context

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A30 · Structured Logging and Correlation](../architecture/A30-structured-logging-and-correlation.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [S08 · ASP.NET Adapters](S08-aspnet-adapters.md)
- [S35 · ASP.NET Core API Versioning](S35-api-versioning-aspnet.md)

ASP.NET Core receives an external correlation header.

## Implementation Rules

1. Install request context before code that consumes it.
2. Validate incoming correlation values and derive the actor
   from the authenticated principal.
3. Dispose logging scopes when the pipeline unwinds.

## Good Example

Snapshot only the identifiers required for a queued job.
Reading HttpContext from the worker can produce an empty or
unrelated principal.

[View C# example for S24](references/S24.cs.txt)

### Overlapping request logs

#### Arrange

Run two requests with distinct context values on the same
worker.
Delay the first after authentication.

#### Exercise the boundary

Complete the second with an exception and resume the first.
Capture structured records rather than rendered console
strings.

#### Inspect the outcome

Group by correlation ID.
Each group has the expected actor and completion status and
neither contains credentials or the other request's fields.

### A30 · Structured Logging and Correlation

Bind context before the first access event and clear it on
every exit.
Keep exception details inside protected logs.
In production limit EF database command logging to Warning to
avoid SQL noise and allocations.

Issue two overlapping requests and one background operation.
Check each event has the correct correlation fields and no
credential, raw token or unrelated actor.

### Review against A30

Configure one structured sink per host.
Include timestamp, level, logger, message, service, request
ID, trace ID and span ID when available.
Derive actor fields from verified identity only.

Structured fields increase storage but support precise
incident queries.

### Regression check

Run two parallel requests with distinct GUIDs and one invalid
header.
Check response IDs and absence of leaked scope values.

## Anti-Pattern

Replacing a trusted trace context with a caller-controlled
request identifier.

## Verification

Run concurrent requests with distinct identities and throw
inside one endpoint.
Check the response headers and the next request for scope
leakage.
