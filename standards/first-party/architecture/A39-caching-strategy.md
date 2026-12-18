---
id: A39
title: Caching Strategy
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A39.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A39.cs.txt
    kind: code
related:
  - A50
---
# Caching Strategy

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [CA02 · Client-Side Cache Invalidation and Reconnection](cache/CA02-client-side-cache-invalidation-and-reconnection.md)
- [T12 · Bloom Filter Sizing and Safe Negative Lookups](technologies/T12-bloom-filter-sizing-and-safe-negative-lookups.md)
- [A56 · Cache Stampede Protection](A56-cache-stampede-protection.md)
- [A50 · Cache Invalidation](A50-cache-invalidation.md)

Repeated reads justify caching a derived view.

- [CA01 · Redis Eviction and Origin Capacity](cache/CA01-redis-eviction-and-origin-capacity.md)

## Normative Rules

1. Name the origin of truth, key dimensions, freshness bound,
   invalidation trigger and fallback budget.
2. Split policies for reconstructible reads and security state.

## Boundary Constraints

Use cache-aside for bounded read projections.
A Redis timeout, malformed value or failed fill permits a controlled
origin read only within its concurrency quota.
A failed session lookup cannot establish identity.
Never introduce a silent in-process substitute.

## Example

[Python](references/A39.py.txt) · [C#](references/A39.cs.txt)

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

### S33 · C# — Redis Caching Decorator

Decorate the read handler at composition time.
Derive a versioned key from normalized query fields and visibility
scope.
Cache only successful representations with an explicit expiry.

### P35 · Python — Cache-Aside with Redis

Implement the cache as a decorator of the search port.
Bypass pages with a cursor.
Include tenant, normalized query and category, price bounds, sort and
limit in a canonical key.
Hash the serialized tuple and use a schema prefix.
Set ex on every fill and bound fallback to origin capacity.

### S39 · C# — Cache TTL .NET

Choose a TTL from the permitted staleness of each query.
Apply bounded jitter within that limit.
Invalidate after commit and version keys when the payload changes.

## Trade-offs

Short TTL limits staleness but increases origin traffic.
A hidden memory fallback creates inconsistent nodes.

## Verification Signals

Disable Redis and drive more misses than the origin budget.
Verify bounded parallel reads, a controlled 503 on saturation and denied
access for unresolved sessions.

## Anti-Patterns

Treating an unavailable session store as an anonymous success.
