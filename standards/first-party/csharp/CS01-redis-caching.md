---
id: CS01-redis-caching
title: C# Redis Caching
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - redis
tier: core
maturity: theory-only
evidence: []
implements:
  - A01-service-boundaries
---
# C# Redis Caching

## Scope

This standard applies to C# services that use Redis for read caching or ephemeral state.
Developers must define bounded TTLs and explicit key namespaces at the cache boundary.
This document excludes Redis cluster topology and persistence administration.

## Implementation Rules

1. Every cache entry must specify an explicit finite TTL when written to Redis.
2. Cache keys must include a versioned service prefix to prevent cross-service collisions.
3. A cache client must propagate `CancellationToken` to every asynchronous Redis call.
4. When Redis is unavailable, a read cache must degrade explicitly rather than corrupting domain state.

## Good Example

```csharp
public async Task SetProfileAsync(string id, string payload, CancellationToken ct)
{
    var key = $"users:v1:profile:{id}";
    await _cache.SetStringAsync(key, payload, new DistributedCacheEntryOptions
    {
        AbsoluteExpirationRelativeToNow = TimeSpan.FromMinutes(5),
    }, ct);
}
```

## Anti-Pattern

```csharp
public Task SetProfileAsync(string id, string payload) =>
    _cache.SetStringAsync(id, payload); // Missing namespace, TTL, and CancellationToken.
```

## Verification

- Unit tests verify key prefixing, non-null expiration options, and cancellation propagation.
- Code review confirms no unbounded cache writes or raw unversioned keys exist.
