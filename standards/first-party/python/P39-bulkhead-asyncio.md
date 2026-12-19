---
id: P39
title: Python — Bulkheads with asyncio
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: production
maturity: theory-only
evidence: []
implements:
  - A55
related:
  - C06
---
# Python — Bulkheads with asyncio

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A55 · Bulkhead Isolation](../architecture/A55-bulkhead-isolation.md)
- [P35 · Cache-Aside with Redis](P35-redis-cache-aside.md)
- [P38 · Circuit Breaker](P38-circuit-breaker-python.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Async dependencies need independent capacity.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. Allocate asyncio.Semaphore capacity separately per dependency.
2. Bound the upstream queue as well as acquisition time.
3. Match HTTPX and SQLAlchemy pools to the permitted concurrency.
4. Release acquired permits in finally and propagate task
   cancellation.

## Good Example

Search and checkout use separate budgets.
A full search queue returns an explicit overload response without
waiting on the checkout pool.
Keep acquisition and operation timeouts distinguishable in
metrics.

[View Python example for P39](references/P39.py.txt)

### One dependency monopolizes capacity

#### Arrange

Block requests to the slow provider while issuing low-cost
requests to an unrelated provider.
Track permits and waiting callers separately.

#### Exercise the boundary

Fill the slow queue and cancel a waiter before releasing any
in-flight operation.
Measure response times on the healthy path.

#### Inspect the outcome

The slow provider sheds excess work and eventually regains every
permit.
Inspect shared pools if the unrelated route also stalls.

### A55 · Bulkhead Isolation

An API can continue accepting account reads while an
administration worker cannot reach its provider.
Isolate worker credentials, host dependencies and connection
pools.
Apply a short bounded wait and 503 when a dependency's permits run
out.

Exhaust one dependency while sending control traffic to another.
Check that waiting, rejected and running work stay within limits
after cancellations.

### Review against A55

Separate process failure domains before adding in-process limits.
Give each scarce store, search client and background queue an
explicit capacity budget.

Reserved capacity protects critical traffic but can sit idle.

### Regression check

Saturate the search pool and cancel one task.
Verify another dependency remains usable and the permit returns.

## Anti-Pattern

Allowing every incoming request to wait indefinitely for one
global semaphore.

## Verification

Block search, cancel a waiting request and cancel a running
request.
Verify no permit leaks, bounded waiting and successful unrelated
operations.
