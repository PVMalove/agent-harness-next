---
id: P40
title: Python — Redis Cache Stampede Protection
audience: [developer, code-review]
languages: [python]
technologies: [redis]
tier: highload
maturity: theory-only
evidence: []
implements: [A56]
related: [C06]
---
# Python — Redis Cache Stampede Protection

## Scope

Many Python processes refresh one Redis key.

This design has no verified implementation in the reference set. Test it before adoption.

## Implementation Rules

1. Coalesce local tasks per key and obtain a Redis NX lease with a finite PX lifetime.
2. Check ownership atomically on write and release.
3. Vary data TTL.

## Good Example

[View Python example for P40](references/P40.py.txt)

## Anti-Pattern

Unconditionally deleting a lease after a slow refresh. For Redis Cluster, placing script keys in different hash slots.

## Verification

Expire a lease during load. Verify the second loader wins and the first write fails. Use a shared hash tag for both keys on a cluster.
