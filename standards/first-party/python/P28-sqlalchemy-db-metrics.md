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

### Unbounded dimensions

#### Arrange

Send a fixed set of route and outcome combinations with many
distinct resource IDs.
Capture series counts before and after.

#### Exercise the boundary

Compare the route template to the raw request path in exported
attributes.
Check exception reasons for embedded free text.

#### Inspect the outcome

Series growth should follow the route and outcome combinations.
Move individual resource identifiers to logs or sampled spans.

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
