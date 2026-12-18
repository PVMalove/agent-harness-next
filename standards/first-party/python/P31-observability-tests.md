---
id: P31
title: Python — Observability Tests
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
    path: standards/first-party/python/references/P31.py.txt
    kind: code
implements:
  - A17
  - A33
related:
  - C09
---
# Python — Observability Tests

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)
- [A33 · Metrics and Cardinality](../architecture/A33-metrics-and-cardinality.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P13 · JSON Logging with Context Variables](P13-logging-json-contextvars.md)

A test suite checks logs, spans and metrics.

## Implementation Rules

1. Use a fresh metrics registry, a captured JSON sink and a test span
   exporter.
2. Drive the real middleware and transport boundary.
3. Test success, validation, technical failure and cancellation.
4. Release providers and fixture overrides between cases.

## Good Example

Start two overlapping requests with distinct IDs.
Record one accepted event and process it in a worker fixture.
Compare the consumer parent and the originating trace independently from
the event ID.

[View Python example for P31](references/P31.py.txt)

### A trace with a failed dependency

#### Arrange

Configure an in-memory exporter and a test log sink
before the application starts.
Give the request a known trace parent and simulate a
failed downstream call.

#### Exercise the boundary

Send a second successful request through the same
client.
Flush the exporter and group the completed spans, log
records and request counts by operation.

#### Inspect the outcome

The failure is visible on the first trace.
The second request has independent context and a
successful outcome.
Check that the request counter increments twice even if
only one trace is sampled.

### A17 · Testing Strategy

Make boundaries executable.
Inspect imports or assembly references, validate each host's dependency
graph and include a deliberately invalid fixture to prove the check
detects the breach.

Run the domain suite with external clients absent.
Run the integration case against the target database engine, including
the provider-specific concurrency conflict.

### A33 · Metrics and Cardinality

Track pool checkout pressure, SQL failures, active requests and message
age alongside request duration.
Estimate series count as the product of label cardinalities and
histogram buckets.

Record the series count before and after random path parameters and
unmatched URLs.
Inspect failure and cancellation paths for gauges that never decrement.

### Review against A17

Classify each rule by the lowest level that can disprove it.
Use pure tests for aggregate transitions, a real provider for SQL
semantics, loopback HTTP for binding and a cross-service test for
delivery.

A small integration suite takes longer per case but catches mapping
errors that mocks hide.

## Anti-Pattern

Asserting on a process-wide cumulative counter left by previous tests.

## Verification

Restart the exporter during a request and wait for the next export interval.
Confirm that the request still completes and inspect the missing span count
through a separate diagnostic path.

Run the tests twice in a single interpreter.
Assert no duplicate metric registration, no residual context, one access
event per request and zero in-flight work after cancellation.
