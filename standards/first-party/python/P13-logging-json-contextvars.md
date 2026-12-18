---
id: P13
title: Python — JSON Logging with Context Variables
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
    path: standards/first-party/python/references/P13.py.txt
    kind: code
implements:
  - A16
  - A30
related:
  - C09
---
# Python — JSON Logging with Context Variables

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A16 · Observability](../architecture/A16-observability.md)
- [A30 · Structured Logging and Correlation](../architecture/A30-structured-logging-and-correlation.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P26 · OpenTelemetry](P26-opentelemetry-python.md)

Concurrent Python tasks emit request logs.

## Implementation Rules

1. Configure logging once in each entry point before starting
   consumers.
2. Select JSON for deployed processes and opt into color only on a
   local terminal.
3. Read ContextVar values when formatting a record.
4. Include the service, logger, level, request ID and active trace
   identifiers.
5. Reset tokens in reverse binding order.

## Good Example

When a background job starts without an HTTP request it must not
inherit a previous actor.
Bind the message context and preserve a missing value explicitly.
Do not include bearer tokens, raw actor headers or entire
payloads.

[View Python example for P13](references/P13.py.txt)

### Overlapping request logs

#### Arrange

Run two requests with distinct context values on the same worker.
Delay the first after authentication.

#### Exercise the boundary

Complete the second with an exception and resume the first.
Capture structured records rather than rendered console strings.

#### Inspect the outcome

Group by correlation ID.
Each group has the expected actor and completion status and
neither contains credentials or the other request's fields.

### A16 · Observability

The API reports acceptance, the publisher reports
commit-to-confirm delay, and the consumer reports processing
outcome.
A successful HTTP response alone says nothing about broker
progress.

Stop delivery while the API remains healthy.
Find the oldest unsent event, distinguish a stuck publisher from a
slow consumer and follow one trace through the handoff.

### A30 · Structured Logging and Correlation

Bind context before the first access event and clear it on every
exit.
Keep exception details inside protected logs.
In production limit EF database command logging to Warning to
avoid SQL noise and allocations.

Issue two overlapping requests and one background operation.
Check each event has the correct correlation fields and no
credential, raw token or unrelated actor.

## Anti-Pattern

Keeping the current actor in a mutable module dictionary shared by
tasks.

## Verification

Capture concurrent requests with different actors and an
uncorrelated job.
Decode every output line as JSON.
Verify identifiers match active spans and a logging exception
cannot leak the previous context.
