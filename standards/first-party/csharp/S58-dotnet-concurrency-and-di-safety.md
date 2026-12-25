---
id: S58
title: C# — .NET Concurrency and DI Safety
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S58.cs.txt
    kind: code
implements:
  - A13
  - A55
related:
  - C06
---
# C# — .NET Concurrency and DI Safety

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A13 · Dependency Injection](../architecture/A13-dependency-injection.md)
- [A55 · Bulkhead Isolation](../architecture/A55-bulkhead-isolation.md)
- [S01 · Solution Layout](S01-solution-layout.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A .NET worker consumes concurrent jobs with scoped services.

## Implementation Rules

1. Keep singleton services free of request state.
2. Resolve scoped dependencies per concurrent operation.
3. Await all operations before disposing their owning scopes and
   propagate cancellation through each branch.

4. Diagnose ThreadPool starvation with queue length, completed work and
   thread stacks. Remove synchronous waits before increasing worker limits.
5. Prefer Task by default. Await a ValueTask once or convert it once
   with AsTask when several consumers must share the result.
6. Read IOptionsMonitor.CurrentValue at the operation boundary.
   Use Lazy for deferred client construction only with a suitable lifetime.

## Good Example

Two parallel reads using one scoped DbContext can overlap before either
materializes.
Serialize them for one transaction or use independent scopes when
separate snapshots are acceptable.

[View C# example for S58](references/S58.cs.txt)

### Two deliveries in parallel

#### Arrange

Instrument the scoped transaction object with a test identity.
Resolve the handler and repository within one delivery.

#### Exercise the boundary

Hold the first delivery open while starting a second.
Cancel the first during an awaited store call.

#### Inspect the outcome

The first scope releases its resources independently.
Both components in the second scope still share their own active
transaction.

### A13 · Dependency Injection

Create an asynchronous scope inside each consumer iteration.
Await handler completion and disposal before returning a
worker slot. Keep the singleton reader independent of scoped
state.

Record scope identity across overlapping jobs. Cancel one
and ensure its disposal cannot close the other job's
context.

### A55 · Bulkhead Isolation

An API can continue accepting account reads while an administration
worker cannot reach its provider.
Isolate worker credentials, host dependencies and connection pools.
Apply a short bounded wait and 503 when a dependency's permits run out.

Exhaust one dependency while sending control traffic to another.
Check that waiting, rejected and running work stay within limits after
cancellations.

### Review against A13

List each process and the resources it owns.
Allocate long-lived pools once, per-operation state within the
operation, and short-lived handlers at composition.

Explicit constructors expose dependencies at the cost of additional
wiring.

## Anti-Pattern

Blocking on Task.Result while holding a pool thread or caching a scoped
dependency in a global Lazy.

## Verification

Repeat the test after a handler throws during disposal. Verify that siblings
finish or observe cancellation before their own scopes close. Read the queue
again to prove that a failed task did not strand the remaining work.

Synchronize both reads at a barrier and cancel one.
Check context identities, disposal order and the absence of background
access after scope exit.
