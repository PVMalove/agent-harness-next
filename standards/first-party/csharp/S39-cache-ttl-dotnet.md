---
id: S39
title: C# — Cache TTL .NET
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S39.cs.txt
    kind: code
implements:
  - A50
  - A39
related:
  - C06
---
# C# — Cache TTL .NET

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A39 · Caching Strategy](../architecture/A39-caching-strategy.md)
- [A50 · Cache Invalidation](../architecture/A50-cache-invalidation.md)
- [S33 · Redis Caching Decorator](S33-caching-decorator-redis.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Cached DTOs evolve and expire across many .NET replicas.

## Implementation Rules

1. Choose a TTL from the permitted staleness of each query.
2. Apply bounded jitter within that limit.
3. Invalidate after commit and version keys when the payload changes.

## Good Example

A reader loads revision seven while a writer commits revision eight.
Use a version check or a new generation key to prevent the older fill
from replacing current data.

[View C# example for S39](references/S39.cs.txt)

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

### A50 · Cache Invalidation

For a first-page search cache, derive a key from scope, normalized
query, filters, ordering and page size.
Bypass cursor pages.
For strict views guard publication with the source revision to reject a
late fill.

Start a fill, update the source and finish the old fill.
Require either rejection or a stale interval within the documented
TTL-only allowance.

### A39 · Caching Strategy

Read the remaining Redis expiry after
setting an entry through the .NET client.
Distinguish a missing value from a stored
empty payload. Apply an explicit negative
cache lifetime.

Use an isolated key prefix and a short test
lifetime. Verify the origin is queried again
after expiry.

### Review against A50

Identify every cached representation affected by a write.
Choose explicit invalidation, versioned replacement or TTL-only expiry
from the freshness contract.
Set the maximum lifetime even if invalidation is reliable.

Write-through raises write latency.
Cache-aside permits a stale window on missed invalidation.

## Anti-Pattern

Writing a cache entry without expiry and expecting deployment to remove
incompatible values.

## Verification

Replay an old invalidation after a newer value has been stored. Confirm that
it cannot restore an older representation. Track subsequent origin calls to
identify a loop of redundant cache misses.

Pause a fill across a write and inspect the next hit.
Advance the clock and verify that the entry expires even when
invalidation is lost.
