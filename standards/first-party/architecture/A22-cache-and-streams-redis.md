---
id: A22
title: Redis Caches and Streams
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - redis
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A53
---
# Redis Caches and Streams

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [CA01 · Redis Eviction and Origin Capacity](cache/CA01-redis-eviction-and-origin-capacity.md)
- [CA02 · Client-Side Cache Invalidation and Reconnection](cache/CA02-client-side-cache-invalidation-and-reconnection.md)
- [T01 · Redis Sorted Sets for Bounded Ordered Indexes](technologies/T01-redis-sorted-sets-for-bounded-ordered-indexes.md)
- [T02 · Redis Lua for Atomic Conditional Updates](technologies/T02-redis-lua-for-atomic-conditional-updates.md)
- [A53 · Messaging Transport Selection](A53-messaging-transport-selection.md)

Redis carries temporary state, jobs or notifications.

- [RC01 · Redis Expiration and Conditional TTL Updates](cache/redis/RC01-redis-expiration-and-conditional-ttl-updates.md)
- [RC02 · Redis SCAN Cursor Iteration](cache/redis/RC02-redis-scan-cursor-iteration.md)
- [RC03 · Redis Streams XAUTOCLAIM Recovery](cache/redis/RC03-redis-streams-xautoclaim-recovery.md)

## Normative Rules

1. Classify each Redis key as a reconstructible view, a temporary
   conversation, a session or a stream.
2. Assign an expiry, recovery policy and namespace per role.

## Boundary Constraints

On a disconnected stream consumer, inspect pending entries and reclaim
stale deliveries before trimming.
For Pub/Sub, recover from missed hints with a fresh snapshot.
Never transfer this loss model to an inbox.

## Example

```redis
XGROUP CREATE jobs workers 0 MKSTREAM
XREADGROUP GROUP workers w1 COUNT 10 STREAMS jobs >
# After the durable effect, acknowledge the delivered ID.
XACK jobs workers 1710000000000-0
```

### Eviction versus replay

#### Arrange

Materialize a query cache from a persistent source and enqueue a
separate delivery in a consumer group.

#### Exercise the boundary

Expire the cached value and interrupt the consumer before it
acknowledges its entry.
Inspect pending state before recovery.

#### Inspect the outcome

Rebuild the query from source.
Recover the stream entry by its ID and verify its durable effect before
acknowledging it.

### S18 · C# — Redis Streams with StackExchange.Redis

Create the stream group at a deliberate starting position.
Give live consumers distinct identities.
Process pending entries after worker loss and acknowledge only durable
effects.

### P18 · Python — Redis Streams with redis-py

Own one redis.asyncio pool per host and close it on shutdown.
Create the stream group idempotently.
Assign a distinct consumer identity, bound read count and wait time, and
recover pending work using the idle threshold.
Persist the effect before XACK.
Use Pub/Sub only for hints that a snapshot can repair.

### S33 · C# — Redis Caching Decorator

Decorate the read handler at composition time.
Derive a versioned key from normalized query fields and visibility
scope.
Cache only successful representations with an explicit expiry.

## Trade-offs

Stream retention enables recovery but consumes memory until entries are
safe to trim.

## Verification Signals

Evict a view, interrupt a session lookup and stop a stream consumer
before ACK.
Expect bounded reload, denied access and recoverable delivery
respectively.

## Anti-Patterns

Using Pub/Sub as the only record of a payment.
