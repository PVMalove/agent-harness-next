---
id: S43
title: C# — Dependency Isolation
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S43.cs.txt
    kind: code
implements:
  - A55
related:
  - C06
---
# C# — Dependency Isolation

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A55 · Bulkhead Isolation](../architecture/A55-bulkhead-isolation.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S22 · Telegram and External Clients](S22-telegram-and-external-clients.md)
- [S23 · S3 Object Storage](S23-object-storage-s3-client.md)

.NET hosts compete for a constrained dependency.

## Implementation Rules

1. Allocate separate concurrency budgets per constrained
   dependency.
2. Bound queue length and waiting time.
3. Release the permit only after the protected operation
   finishes.

## Good Example

A slow image provider occupies all image permits.
Order reads retain their own permits and can still reach the
database.
Reject excess image work before opening a socket.

[View C# example for S43](references/S43.cs.txt)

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
Apply a short bounded wait and 503 when a dependency's permits
run out.

Exhaust one dependency while sending control traffic to another.
Check that waiting, rejected and running work stay within limits
after cancellations.

### Review against A55

Separate process failure domains before adding in-process
limits.
Give each scarce store, search client and background queue an
explicit capacity budget.

Reserved capacity protects critical traffic but can sit idle.

### Regression check

Register the budget as a singleton.
Hold eight reads open and check the ninth fails while another
dependency continues.

## Anti-Pattern

Registering a fresh semaphore per request so that every caller
sees free permits.

## Verification

Block image responses, cancel queued callers and throw inside
one admitted call.
Check permit recovery and unrelated route latency.
