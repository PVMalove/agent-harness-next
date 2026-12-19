---
id: CA01
title: Redis Eviction and Origin Capacity
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [redis]
tier: highload
maturity: theory-only
evidence: []
related:
  - A39
---
# Redis Eviction and Origin Capacity

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A39 · Caching Strategy](../A39-caching-strategy.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](CA02-client-side-cache-invalidation-and-reconnection.md)
- [RC01 · Redis Expiration and Conditional TTL Updates](redis/RC01-redis-expiration-and-conditional-ttl-updates.md)
- [RC02 · Redis SCAN Cursor Iteration](redis/RC02-redis-scan-cursor-iteration.md)
- [T12 · Bloom Filter Sizing and Safe Negative Lookups](../technologies/T12-bloom-filter-sizing-and-safe-negative-lookups.md)

A shared cache approaches its memory limit.
Choose an eviction policy only after classifying which
values can disappear and estimating the load that
misses send to the backing store.

## Normative Rules

- The owner must separate disposable query data from
  state that cannot tolerate eviction.
- Configure a memory limit and reserve process
  headroom for allocator overhead, replication and
  persistence.
- The application must handle rejected cache writes
  without repeating a successful business operation.

## Boundary Constraints

An allkeys policy can evict entries without a TTL.
A volatile policy has only expiring keys as candidates.
When no eligible keys exist a write requiring more
memory can fail.
A TTL bounds age but does not guarantee residency
until expiry.

## Example

```text
incoming reads = 20000 per second
normal hit ratio = 0.98 -> 400 misses per second
degraded hit ratio = 0.80 -> 4000 misses per second
origin allowance = 1500 reads per second
```

Without coalescing, the degraded workload exceeds the
illustrative origin allowance by 2500 reads each
second.
Reserve capacity for foreground writes and probes.
Enforce the fallback budget before acquiring a
database connection.
Define which responses may use a stale copy.

### Failure exercise

Replay a hot working set with a stream of large
one-time entries.
Compare allkeys-lfu and allkeys-lru on the same trace.
Introduce a memory limit and record evictions,
rejected writes and origin latency.

### Recovery and acceptance

Stop low-value fills first.
Coalesce requests for shared keys and reject excess
misses when no safe stale value exists.
Restore fill traffic gradually after memory use
stabilizes.
Verify that hot keys regain useful residency.

| Condition | Choice |
| --- | --- |
| Reconstructible hot entries | Evaluate allkeys-lru |
| Frequency dominates recency | Evaluate allkeys-lfu |
| Eviction forbidden | Handle noeviction write errors |

## Trade-offs

Frequency-based eviction can favor recurring keys.
Recency-based eviction can adapt faster to a changing
working set.
The correct choice depends on measured access patterns
and the cost of each miss.

## Verification Signals

- Track hit and miss rates per workload, evicted keys,
  expirations, memory fragmentation and backing store
  waits.
- Exercise a cold restart with normal writes still
  active.
- Verify that memory pressure cannot evict session
  authority.

### Technical reference

[Redis Eviction and Origin Capacity — source documentation](https://redis.io/docs/latest/develop/reference/eviction/)

## Anti-Patterns

- Treating the configured memory limit as the entire
  container budget.
- Falling through to unlimited database reads when the
  cache becomes unavailable.
