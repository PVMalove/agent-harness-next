---
id: P35
title: Python — Cache-Aside with Redis
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - redis
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P35.py.txt
    kind: code
implements:
  - A39
  - A50
related:
  - C06
---
# Python — Cache-Aside with Redis

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A39 · Caching Strategy](../architecture/A39-caching-strategy.md)
- [A50 · Cache Invalidation](../architecture/A50-cache-invalidation.md)
- [CA01 · Redis Eviction and Origin Capacity](../architecture/cache/CA01-redis-eviction-and-origin-capacity.md)
- [T12 · Bloom Filter Sizing and Safe Negative Lookups](../architecture/technologies/T12-bloom-filter-sizing-and-safe-negative-lookups.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A read port caches a Redis response.

## Implementation Rules

1. Implement the cache as a decorator of the search port.
2. Bypass pages with a cursor.
3. Include tenant, normalized query and category, price bounds, sort and
   limit in a canonical key.
4. Hash the serialized tuple and use a schema prefix.
5. Set ex on every fill and bound fallback to origin capacity.

## Good Example

Case-fold and trim only values that the search backend treats
equivalently.
A malformed cache value is a miss.
On an unavailable cache serve an origin result only within the
configured quota.
Never use this policy for session credentials.

[View Python example for P35](references/P35.py.txt)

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

Define a cache Protocol and inject a fake
clock into its test implementation. Normalize
tenant, locale and query options before
deriving the Redis key.

Exercise equivalent parameter orderings and a
second tenant. Check the first two calls
share an entry while the tenant change
misses.

### A50 · Cache Invalidation

Publish invalidation only after the database
transaction completes. Include a monotonic
object version when a slow cache fill can race
with a newer change.

Pause a reader after its database fetch.
Commit a newer version and invalidate. Release
the old reader and inspect the resulting
entry.

## Anti-Pattern

Using a process-random hash or omitting the tenant from the cache key.

## Verification

Compare keys for equivalent inputs, changed tenants and different sort
order.
Verify a cursor page never touches Redis.
Disable the cache and measure concurrent source queries under load.
