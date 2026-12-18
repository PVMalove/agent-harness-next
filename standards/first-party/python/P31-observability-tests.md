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

### Diagnosing a slow request

#### Arrange

Tag a test request with a known correlation ID and capture the baseline
latency distribution for its route.

#### Exercise the boundary

Delay one downstream call without changing the response.
Follow the slow trace to the dependency and locate the matching
completion log.

#### Inspect the outcome

The route histogram shifts and the dependency span accounts for the
extra time.
No request ID appears as a metric label.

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

Run the tests twice in a single interpreter.
Assert no duplicate metric registration, no residual context, one access
event per request and zero in-flight work after cancellation.
