---
id: A56
title: Cache Stampede Protection
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - redis
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A50
---
# Cache Stampede Protection

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A50 · Cache Invalidation](A50-cache-invalidation.md)
- [T02 · Redis Lua for Atomic Conditional Updates](technologies/T02-redis-lua-for-atomic-conditional-updates.md)

Many callers miss the same expensive cache key.

## Normative Rules

1. Elect one local loader for each canonical key.
2. Across replicas acquire an expiring owner token, recheck the cache
   and coordinate publication at the store.

## Boundary Constraints

A loader that loses the lease cannot publish or delete the new owner's
lock.
For one Redis store use an atomic compare-and-write script.
For external mutations use the monotonic fencing rule in A68.
Bound follower polling and cap origin fallback.

## Example

In a Redis lease, the owner token protects the value and the lock in one
atomic store operation.
Use keys in the same hash slot.
Assign a different token to every acquisition.

```lua
if redis.call('GET', KEYS[1]) ~= ARGV[1] then return 0 end
redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
redis.call('DEL', KEYS[1])
return 1
```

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

### S44 · C# — Cache Stampede Protection

Coalesce concurrent misses for the same representation.
Check the cache again after acquiring ownership.
Set a finite lease and publish only while ownership is still valid.

### P40 · Python — Redis Cache Stampede Protection

Combine a per-key local task registry with SET NX PX for a distributed
lease.
Generate an owner token on acquisition.
Atomically check that token when storing and releasing.
Spread successful expirations with bounded jitter.
Guard fallback reads with an independent quota.

## Trade-offs

Coordination reduces duplicate work but adds a waiting path and lease
recovery.

## Verification Signals

Interrupt a leader, allow a replacement to fill, then resume the old
task.
Check the new value remains and one canceled waiter does not cancel the
shared load.

[Catalog evidence, A56](https://github.com/PVMalove/agent-harness-next/issues/834)
Expire a search lease during refresh and check which writer can publish.

## Anti-Patterns

Releasing another loader’s lease with an unconditional delete.
