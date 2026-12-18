---
id: S33
title: C# — Redis Caching Decorator
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - redis
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S33.cs.txt
    kind: code
implements:
  - A39
  - A22
related:
  - C06
---
# C# — Redis Caching Decorator

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A39 · Caching Strategy](../architecture/A39-caching-strategy.md)
- [A22 · Redis Caches and Streams](../architecture/A22-cache-and-streams-redis.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S39 · Cache TTL .NET](S39-cache-ttl-dotnet.md)

A Scrutor decorator caches a derived query in Redis.

## Implementation Rules

1. Decorate the read handler at composition time.
2. Derive a versioned key from normalized query fields and visibility
   scope.
3. Cache only successful representations with an explicit expiry.

## Good Example

An empty page and a Redis miss have different meanings.
Decode the hit before calling the inner handler and discard values
written by an incompatible serializer.

[View C# example for S33](references/S33.cs.txt)

### Private result cached as public

#### Arrange

Request the same product through two identities with different price
visibility.
Populate the cache from the privileged request first.

#### Exercise the boundary

Repeat the public request with matching filters and inspect the resolved
key.
Change only the representation version and repeat.

#### Inspect the outcome

The public response contains no private fields.
Include the effective visibility scope in the key or bypass caching when
it cannot be represented safely.

### A39 · Caching Strategy

Use cache-aside for bounded read projections.
A Redis timeout, malformed value or failed fill permits a controlled
origin read only within its concurrency quota.
A failed session lookup cannot establish identity.
Never introduce a silent in-process substitute.

Disable Redis and drive more misses than the origin budget.
Verify bounded parallel reads, a controlled 503 on saturation and denied
access for unresolved sessions.

### A22 · Redis Caches and Streams

On a disconnected stream consumer, inspect pending entries and reclaim
stale deliveries before trimming.
For Pub/Sub, recover from missed hints with a fresh snapshot.
Never transfer this loss model to an inbox.

Evict a view, interrupt a session lookup and stop a stream consumer
before ACK.
Expect bounded reload, denied access and recoverable delivery
respectively.

### Review against A39

Name the origin of truth, key dimensions, freshness bound, invalidation
trigger and fallback budget.
Split policies for reconstructible reads and security state.

Short TTL limits staleness but increases origin traffic.
A hidden memory fallback creates inconsistent nodes.

## Anti-Pattern

Enabling an unbounded database fallback for all cache failures or
silently replacing Redis with process memory.

## Verification

Count handler invocations on a miss followed by a hit.
Change the tenant and representation version separately and confirm that
neither request reuses the previous entry.
