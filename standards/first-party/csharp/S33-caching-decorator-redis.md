---
id: S33
title: C# — Redis Caching Decorator
audience: [developer, code-review]
languages: [csharp]
technologies: [redis]
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S33.cs.txt
    kind: code
implements: [A39, A22]
related: [C06]
---
# C# — Redis Caching Decorator

## Scope

A Scrutor decorator caches a derived query in Redis.

## Implementation Rules

1. Wrap the typed query port and scope keys by tenant and revision.
2. Apply TTL jitter and bound origin concurrency when Redis fails.
3. Keep authentication state outside this fallback.

## Good Example

[View C# example for S33](references/S33.cs.txt)

## Anti-Pattern

Enabling an unbounded database fallback for all cache failures or silently replacing Redis with process memory.

## Verification

Break Redis at peak load and measure concurrent SQL calls. Verify excess work fails quickly and session validation stays closed.
