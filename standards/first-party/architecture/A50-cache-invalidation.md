---
id: A50
title: Cache Invalidation
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A39
---
# Cache Invalidation

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [CA01 · Redis Eviction and Origin Capacity](cache/CA01-redis-eviction-and-origin-capacity.md)
- [CA03 · HTTP Shared Caches and Private Representations](cache/CA03-http-shared-caches-and-private-representations.md)
- [A39 · Caching Strategy](A39-caching-strategy.md)

A write changes a cached representation.

- [CA02 · Client-Side Cache Invalidation and Reconnection](cache/CA02-client-side-cache-invalidation-and-reconnection.md)

## Normative Rules

1. Identify every cached representation affected by a write.
2. Choose explicit invalidation, versioned replacement or TTL-only
   expiry from the freshness contract.
3. Set the maximum lifetime even if invalidation is reliable.

## Boundary Constraints

For a first-page search cache, derive a key from scope, normalized
query, filters, ordering and page size.
Bypass cursor pages.
For strict views guard publication with the source revision to reject a
late fill.

## Example

```sql
UPDATE cache_entries SET revision = :revision, payload = :payload
WHERE key = :key AND revision < :revision;
```

### Late cache refill

#### Arrange

Delay a reader after it obtains revision four.
Commit revision five and invalidate the cached representation.

#### Exercise the boundary

Allow a second reader to populate five and then release the original
reader.
Inspect both value and expiry after the late write.

#### Inspect the outcome

A version fence prevents regression.
If the design accepts stale refills, measure their worst visible
duration against the declared freshness limit.

### S39 · C# — Cache TTL .NET

Choose a TTL from the permitted staleness of each query.
Apply bounded jitter within that limit.
Invalidate after commit and version keys when the payload changes.

### P35 · Python — Cache-Aside with Redis

Implement the cache as a decorator of the search port.
Bypass pages with a cursor.
Include tenant, normalized query and category, price bounds, sort and
limit in a canonical key.
Hash the serialized tuple and use a schema prefix.
Set ex on every fill and bound fallback to origin capacity.

### A39 · Caching Strategy

Use cache-aside for bounded read projections.
A Redis timeout, malformed value or failed fill permits a controlled
origin read only within its concurrency quota.
A failed session lookup cannot establish identity.
Never introduce a silent in-process substitute.

Disable Redis and drive more misses than the origin budget.
Verify bounded parallel reads, a controlled 503 on saturation and denied
access for unresolved sessions.

## Trade-offs

Write-through raises write latency.
Cache-aside permits a stale window on missed invalidation.

## Verification Signals

Start a fill, update the source and finish the old fill.
Require either rejection or a stale interval within the documented
TTL-only allowance.

## Anti-Patterns

Deleting the key before commit and allowing an immediate stale refill.
