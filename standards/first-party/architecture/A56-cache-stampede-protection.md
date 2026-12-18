---
id: A56
title: Cache Stampede Protection
audience: [architect, code-review]
languages: [any]
technologies: [redis]
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A50]
---
# Cache Stampede Protection

## Scope

Many callers miss the same expensive cache key.

## Normative Rules

1. Coalesce loads per key.
2. Use a bounded lease with a monotonic fencing token across replicas and vary expiry times.

## Boundary Constraints

The store must reject stale writers. During cache failure, cap concurrent origin reads.

## Example

```sql
UPDATE fills SET body = :body
WHERE cache_key = :key AND lease_epoch = :my_epoch
RETURNING lease_epoch;
```

## Trade-offs

Coordination reduces duplicate work but adds a waiting path and lease recovery.

## Verification Signals

Pause the lease holder beyond expiry. Let its successor publish and verify that the late result cannot overwrite it.

## Anti-Patterns

Releasing another loader’s lease with an unconditional delete.
