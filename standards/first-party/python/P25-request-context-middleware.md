---
id: P25
title: Python — Request Context Middleware
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P25.py.txt
    kind: code
implements:
  - A30
related:
  - C09
---
# Python — Request Context Middleware

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A30 · Structured Logging and Correlation](../architecture/A30-structured-logging-and-correlation.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P08 · FastAPI Adapters](P08-fastapi-adapters.md)
- [P20 · Input Validation with Pydantic](P20-pydantic-dto-validation.md)

An ASGI app serves overlapping requests.

## Implementation Rules

1. Implement pure ASGI middleware and pass non-HTTP scopes through
   unchanged.
2. Validate or generate X-Request-ID and bind ContextVar tokens before
   logging.
3. Read actor data only from a verified principal.
4. Add the ID when http.response.start passes through send.
5. Restore every token in finally.

## Good Example

The response can stream long after headers leave the app.
Keep context active until the final body or exception.
Emit one access record and avoid duplicating the server access log.
Bind trace fields only when an active span exists.

[View Python example for P25](references/P25.py.txt)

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

### A30 · Structured Logging and Correlation

Bind context before the first access event and clear it on every exit.
Keep exception details inside protected logs.
In production limit EF database command logging to Warning to avoid SQL
noise and allocations.

Issue two overlapping requests and one background operation.
Check each event has the correct correlation fields and no credential,
raw token or unrelated actor.

### Review against A30

Configure one structured sink per host.
Include timestamp, level, logger, message, service, request ID, trace ID
and span ID when available.
Derive actor fields from verified identity only.

Structured fields increase storage but support precise incident queries.

### Regression check

Run two streamed responses and cancel one.
Check exactly one access event per request and no context leakage.

## Anti-Pattern

Logging the same access event from both the middleware and the server
with different identifiers.

## Verification

Run two interleaved streams, malformed request IDs and a canceled
response.
Compare returned headers, logs and span IDs.
Assert a forged user header cannot set the actor and all context is
reset after exit.
