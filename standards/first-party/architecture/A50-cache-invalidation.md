---
id: A50
title: Cache Invalidation
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A39]
---
# Cache Invalidation

## Scope

A write changes a cached representation.

## Normative Rules

1. Invalidate after commit through a durable event.
2. Include a version in the key or reject fills older than the invalidation watermark.

## Boundary Constraints

Set TTL from the freshness contract. Define who updates dependent list and detail keys.

## Example

```sql
UPDATE cache_entries SET revision = :revision, payload = :payload
WHERE key = :key AND revision < :revision;
```

## Trade-offs

Write-through raises write latency. Cache-aside permits a stale window on missed invalidation.

## Verification Signals

Pause a read of revision 8, commit revision 9 and resume the old fill. Revision 8 must not replace 9.

## Anti-Patterns

Deleting the key before commit and allowing an immediate stale refill.
