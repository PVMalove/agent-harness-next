---
id: S44
title: C# — Cache Stampede Protection
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - redis
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S44.cs.txt
    kind: code
implements:
  - A56
related:
  - C06
---
# C# — Cache Stampede Protection

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [T02 · Redis Lua for Atomic Conditional Updates](../architecture/technologies/T02-redis-lua-for-atomic-conditional-updates.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](../architecture/cache/CA02-client-side-cache-invalidation-and-reconnection.md)
- [A56 · Cache Stampede Protection](../architecture/A56-cache-stampede-protection.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Concurrent .NET callers refresh the same missing key.

## Implementation Rules

1. Coalesce concurrent misses for the same representation.
2. Check the cache again after acquiring ownership.
3. Set a finite lease and publish only while ownership is still
   valid.

## Good Example

Use a unique owner token for each lease acquisition. The Lua fragment
assumes a nonempty, canonical hash tag shared by both keys.

A slow loader outlives its lease and another replica fills the
entry.
The original loader must lose its right to publish or delete the
replacement lease.

[View C# example for S44](references/S44.cs.txt)

### Expired fill ownership

#### Arrange

Pause loader A after it acquires a lease.
Advance the clock until loader B acquires a new token for the same
key.

#### Exercise the boundary

Let B write a fresh value and pause before release.
Resume A and attempt both publication and lease deletion with the
old token.

#### Inspect the outcome

Both stale operations must fail their token checks.
The value and current lease remain under B's control.

### A56 · Cache Stampede Protection

A loader that loses the lease cannot publish or delete the new
owner's lock.
For one Redis store use an atomic compare-and-write script.
For external mutations use the monotonic fencing rule in A68.
Bound follower polling and cap origin fallback.

Interrupt a leader, allow a replacement to fill, then resume the
old task.
Check the new value remains and one canceled waiter does not
cancel the shared load.

### Review against A56

Elect one local loader for each canonical key.
Across replicas acquire an expiring owner token, recheck the cache
and coordinate publication at the store.

Coordination reduces duplicate work but adds a waiting path and
lease recovery.

### Regression check

Pause the old loader until a successor publishes.
Confirm its stale epoch fails and retry after a failed shared
task.

## Anti-Pattern

Allowing cancellation of one waiter to cancel a shared refresh for
every caller.

## Verification

Race two replicas against a hot key.
Expire the first lease during origin I/O and confirm the newer
value survives the late completion.
