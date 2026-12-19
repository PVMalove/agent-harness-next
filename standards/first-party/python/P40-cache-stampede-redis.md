---
id: P40
title: Python — Redis Cache Stampede Protection
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - redis
tier: highload
maturity: theory-only
evidence: []
implements:
  - A56
related:
  - C06
---
# Python — Redis Cache Stampede Protection

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A56 · Cache Stampede Protection](../architecture/A56-cache-stampede-protection.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](../architecture/cache/CA02-client-side-cache-invalidation-and-reconnection.md)
- [T02 · Redis Lua for Atomic Conditional Updates](../architecture/technologies/T02-redis-lua-for-atomic-conditional-updates.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Many Python processes refresh one Redis key.

This design has no verified implementation in the reference set.
Test it before adoption.

## Implementation Rules

1. Combine a per-key local task registry with SET NX PX for a
   distributed lease.
2. Generate an owner token on acquisition.
3. Atomically check that token when storing and releasing.
4. Spread successful expirations with bounded jitter.
5. Guard fallback reads with an independent quota.

## Good Example

The adapter below assumes local coalescing and a bounded loader.
Its hash tag covers both keys. A failed loader leaves a finite lease.

For Redis Cluster derive the data and lease keys from a common hash tag.
If a remote writer wins, wait for a bounded interval and read the
refreshed value.
A late original task cannot delete its successor's lock.

[View Python example for P40](references/P40.py.txt)

### Expired fill ownership

#### Arrange

Pause loader A after it acquires a lease.
Advance the clock until loader B acquires a new token for the same key.

#### Exercise the boundary

Let B write a fresh value and pause before release.
Resume A and attempt both publication and lease deletion with the old
token.

#### Inspect the outcome

Both stale operations must fail their token checks.
The value and current lease remain under B's control.

### A56 · Cache Stampede Protection

A loader that loses the lease cannot publish or delete the new owner's
lock.
For one Redis store use an atomic compare-and-write script.
For external mutations use the monotonic fencing rule in A68.
Bound follower polling and cap origin fallback.

Interrupt a leader, allow a replacement to fill, then resume the old
task.
Check the new value remains and one canceled waiter does not cancel the
shared load.

### Review against A56

Elect one local loader for each canonical key.
Across replicas acquire an expiring owner token, recheck the cache and
coordinate publication at the store.

Coordination reduces duplicate work but adds a waiting path and lease
recovery.

### Regression check

Expire a lease during load.
Verify the second loader wins and the first write fails.
Use a shared hash tag for both keys on a cluster.

## Anti-Pattern

Unconditionally deleting a lease after a slow refresh.
For Redis Cluster, placing script keys in different hash slots.

## Verification

Suspend one loader across expiry.
Confirm a new owner can publish and the old script returns zero.
Cancel a follower and verify it cannot cancel the shared task.
