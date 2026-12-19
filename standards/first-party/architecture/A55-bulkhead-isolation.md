---
id: A55
title: Bulkhead Isolation
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A54
---
# Bulkhead Isolation

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A54 · Circuit Breaker](A54-circuit-breaker.md)
- [SD01 · Admission Control and Tenant Fairness](system-design/SD01-admission-control-and-tenant-fairness.md)
- [SD02 · Cascading Failure and Retry Amplification](system-design/SD02-cascading-failure-and-retry-amplification.md)
- [T10 · Envoy Upstream Circuit Breaking and Pool Limits](technologies/T10-envoy-upstream-circuit-breaking-and-pool-limits.md)

Slow work on one dependency can starve unrelated traffic.

## Normative Rules

1. Separate process failure domains before adding in-process
   limits.
2. Give each scarce store, search client and background queue an
   explicit capacity budget.

## Boundary Constraints

An API can continue accepting account reads while an
administration worker cannot reach its provider.
Isolate worker credentials, host dependencies and connection
pools.
Apply a short bounded wait and 503 when a dependency's permits run
out.

## Example

```yaml
search: {max_in_flight: 8, queue: 0, on_full: 503}
checkout: {max_in_flight: 24, queue: 4, on_full: 503}
```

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

### S43 · C# — Dependency Isolation

Allocate separate concurrency budgets per constrained dependency.
Bound queue length and waiting time.
Release the permit only after the protected operation finishes.

### P39 · Python — Bulkheads with asyncio

Allocate asyncio.Semaphore capacity separately per dependency.
Bound the upstream queue as well as acquisition time.
Match HTTPX and SQLAlchemy pools to the permitted concurrency.
Release acquired permits in finally and propagate task
cancellation.

### S58 · C# — .NET Concurrency and DI Safety

Keep singleton services free of request state.
Resolve scoped dependencies per concurrent operation.
Await all operations before disposing their owning scopes and
propagate cancellation through each branch.

## Trade-offs

Reserved capacity protects critical traffic but can sit idle.

## Verification Signals

Release the slow dependency after repeatedly cancelling queued work. Verify
that every permit becomes available again. Repeat the original workload to
detect a leak hidden by the initial concurrency allowance.

Exhaust one dependency while sending control traffic to another.
Check that waiting, rejected and running work stay within limits
after cancellations.

[Catalog evidence, A55](https://github.com/PVMalove/agent-harness-next/issues/834)
Exhaust the search semaphore and verify unrelated handlers retain capacity.

## Anti-Patterns

Sharing an unlimited queue across every backend.
