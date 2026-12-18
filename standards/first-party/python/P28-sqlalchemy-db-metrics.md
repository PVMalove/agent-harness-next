---
id: P28
title: Python — SQLAlchemy Database Metrics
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
    path: standards/first-party/python/references/P28.py.txt
    kind: code
implements:
  - A33
related:
  - C09
---
# Python — SQLAlchemy Database Metrics

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A33 · Metrics and Cardinality](../architecture/A33-metrics-and-cardinality.md)
- [C09 · Observability Checklist](../common/C09-observability-checklist.md)
- [P13 · JSON Logging with Context Variables](P13-logging-json-contextvars.md)
- [P26 · OpenTelemetry](P26-opentelemetry-python.md)

An AsyncEngine needs database latency metrics.

## Implementation Rules

1. Attach listeners to AsyncEngine.sync_engine.
2. Record a monotonic start value on the execution context in
   before_cursor_execute.
3. Observe duration on after_cursor_execute and failures on
   handle_error.
4. Export checked-out connections and pool capacity from the pool
   rather than inferred query counts.

## Good Example

A failed connection can reach the error hook before a cursor exists.
Check for the local timing value before reading it.
Avoid raw SQL, parameter values and unbounded exception text as
dimensions.

[View Python example for P28](references/P28.py.txt)

### A cancelled database query

#### Arrange

Attach the SQLAlchemy listeners once to a test engine.
Record pool occupancy, active statements and duration
observations before executing a controlled slow query.

#### Exercise the boundary

Cancel the waiting task and return its connection
through the normal cleanup path.
Run a short successful query on the same pool and
collect a second snapshot.

#### Inspect the outcome

The active gauge returns to its baseline.
The successful statement contributes exactly one
duration sample.
Check the cancellation path for abandoned timing state
and inspect exported labels for raw SQL and parameters.

### A33 · Metrics and Cardinality

Track pool checkout pressure, SQL failures, active requests and
message age alongside request duration.
Estimate series count as the product of label cardinalities and
histogram buckets.

Record the series count before and after random path parameters and
unmatched URLs.
Inspect failure and cancellation paths for gauges that never
decrement.

### Review against A33

Define a finite label vocabulary before registering a metric.
Use method, route template, status class and service.
Keep trace IDs, customer IDs, SQL text and raw paths out of labels.

Coarse dimensions limit drill-down but keep series counts
predictable.

### Regression check

Execute one valid and one invalid statement.
Check two observations, one error and no statement strings in
labels.

## Anti-Pattern

Keeping the start time in one global variable shared by concurrent
queries.

## Verification

Execute a successful query, a syntax error and a failed connection.
Inspect elapsed samples and error counters separately.
Ensure recreating the host does not register duplicate listeners.
