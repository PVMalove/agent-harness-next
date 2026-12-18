---
id: S18
title: C# — Redis Streams with StackExchange.Redis
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - redis
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S18.cs.txt
    kind: code
implements:
  - A22
related:
  - C06
---
# C# — Redis Streams with StackExchange.Redis

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A22 · Redis Caches and Streams](../architecture/A22-cache-and-streams-redis.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S10 · RabbitMQ Messaging](S10-messaging-rabbitmq.md)
- [S11 · Background Services](S11-background-services.md)

A .NET process uses StackExchange.Redis.

- [RC03 · Redis Streams XAUTOCLAIM Recovery](../architecture/cache/redis/RC03-redis-streams-xautoclaim-recovery.md)

## Implementation Rules

1. Create the stream group at a deliberate starting
   position.
2. Give live consumers distinct identities.
3. Process pending entries after worker loss and acknowledge
   only durable effects.

## Good Example

A worker exits after reading a new entry.
Another worker claims it after the idle threshold.
The business key protects against a late completion by the
original worker.

[View C# example for S18](references/S18.cs.txt)

### Eviction versus replay

#### Arrange

Materialize a query cache from a persistent source and
enqueue a separate delivery in a consumer group.

#### Exercise the boundary

Expire the cached value and interrupt the consumer before it
acknowledges its entry.
Inspect pending state before recovery.

#### Inspect the outcome

Rebuild the query from source.
Recover the stream entry by its ID and verify its durable
effect before acknowledging it.

### A22 · Redis Caches and Streams

On a disconnected stream consumer, inspect pending entries
and reclaim stale deliveries before trimming.
For Pub/Sub, recover from missed hints with a fresh
snapshot.
Never transfer this loss model to an inbox.

Evict a view, interrupt a session lookup and stop a stream
consumer before ACK.
Expect bounded reload, denied access and recoverable
delivery respectively.

### Review against A22

Classify each Redis key as a reconstructible view, a
temporary conversation, a session or a stream.
Assign an expiry, recovery policy and namespace per role.

Stream retention enables recovery but consumes memory until
entries are safe to trim.

### Regression check

Disconnect after persistence, reclaim pending entries and
verify inbox deduplication.
Check multiplexer reuse across scopes.

## Anti-Pattern

Connecting for every request or treating a Pub/Sub channel
as recoverable history.

## Verification

Inspect pending entries before and after recovery.
Verify a single effect and check that trimming preserves the
payload needed for recovery.
