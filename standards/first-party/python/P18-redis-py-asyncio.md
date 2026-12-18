---
id: P18
title: Python — Redis Streams with redis-py
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - redis
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P18.py.txt
    kind: code
implements:
  - A22
related:
  - C06
---
# Python — Redis Streams with redis-py

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A22 · Redis Caches and Streams](../architecture/A22-cache-and-streams-redis.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P10 · Messaging with aio-pika](P10-messaging-aio-pika.md)
- [P11 · Background Workers](P11-background-workers.md)

An asyncio worker reads Redis Streams.

- [RC03 · Redis Streams XAUTOCLAIM Recovery](../architecture/cache/redis/RC03-redis-streams-xautoclaim-recovery.md)

## Implementation Rules

1. Own one redis.asyncio pool per host and close it on shutdown.
2. Create the stream group idempotently.
3. Assign a distinct consumer identity, bound read count and wait time,
   and recover pending work using the idle threshold.
4. Persist the effect before XACK.
5. Use Pub/Sub only for hints that a snapshot can repair.

## Good Example

The new-entry selector reads no abandoned pending messages.
A recovery loop uses XAUTOCLAIM and carries its next cursor between
calls.
Keep trimming and retention compatible with the longest recovery window.

[View Python example for P18](references/P18.py.txt)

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

### A22 · Redis Caches and Streams

On a disconnected stream consumer, inspect pending entries and reclaim
stale deliveries before trimming.
For Pub/Sub, recover from missed hints with a fresh snapshot.
Never transfer this loss model to an inbox.

Evict a view, interrupt a session lookup and stop a stream consumer
before ACK.
Expect bounded reload, denied access and recoverable delivery
respectively.

### Review against A22

Classify each Redis key as a reconstructible view, a temporary
conversation, a session or a stream.
Assign an expiry, recovery policy and namespace per role.

Stream retention enables recovery but consumes memory until entries are
safe to trim.

### Regression check

Stop after persistence and reclaim with XAUTOCLAIM.
Verify one effect and inspect persistence and eviction settings in
redis.conf.

## Anti-Pattern

Reading only new IDs forever and leaving failed deliveries pending.

## Verification

Stop a consumer before ACK, reclaim the entry and verify exactly one
business effect.
Test a dropped Redis connection, inspect pending age and confirm
eviction policy does not silently discard required jobs.
