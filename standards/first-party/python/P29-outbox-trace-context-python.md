---
id: P29
title: Python — Outbox Trace Context
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P29.py.txt
    kind: code
implements:
  - A32
related:
  - C09
---
# Python — Outbox Trace Context

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A32 · Async Trace Propagation](../architecture/A32-async-trace-propagation.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P13 · JSON Logging with Context Variables](P13-logging-json-contextvars.md)
- [P26 · OpenTelemetry](P26-opentelemetry-python.md)

An outbox relay resumes tracing after process restart.

## Implementation Rules

1. Serialize only traceparent and optional tracestate when staging
   the event.
2. Deserialize a fresh carrier for each row.
3. Extract context before opening publish_message with producer
   kind.
4. Inject the producer context into broker headers.
5. Open consume_message with consumer kind and release it after
   processing.

## Good Example

A relay restart should not split the trace.
A malformed carrier starts a fresh context without failing delivery.
Preserve the event ID independently of trace sampling or exporter
availability.

[View Python example for P29](references/P29.py.txt)

### Delayed outbox dispatch

#### Arrange

Persist two envelopes from different requests in one batch.
End both producer activities before starting the dispatcher.

#### Exercise the boundary

Process the envelopes in reverse order.
Replace the second trace header with invalid input and repeat the
run.

#### Inspect the outcome

The valid envelope retains its producer relationship.
The malformed envelope starts an independent activity without
inheriting the previous row's context.

### A32 · Async Trace Propagation

After restart the relay extracts the stored parent, starts a
producer span, injects its context and publishes.
The consumer extracts per delivery and restores the previous context
in a finally block.

Trace two consecutive messages on the same worker, one with no
parent.
Confirm that the second never inherits the first message's context.

### Review against A32

Capture trace context at transaction staging time.
Persist only the allowed W3C carrier, not process objects or
arbitrary request headers.

Durable carriers preserve causality but add metadata.
Use links for batches with multiple parents.

### Regression check

Restart between staging and publication.
Check the trace chain through consume_message and handle a malformed
traceparent without losing the event.

## Anti-Pattern

Persisting the in-memory span object or replacing every carrier with
a worker startup context.

## Verification

Queue two unrelated messages, restart the relay and inspect both
consumer parents.
Check missing and malformed headers, no context leakage and a stable
business ID across retries.
