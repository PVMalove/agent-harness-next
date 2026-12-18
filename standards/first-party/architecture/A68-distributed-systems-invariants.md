---
id: A68
title: Distributed Systems Invariants
audience: [architect, code-review]
languages: [any]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A47]
---
# Distributed Systems Invariants

## Scope

A delayed writer can outlive its distributed lease.

## Normative Rules

1. Issue monotonically increasing ownership epochs.
2. Require storage to compare the epoch atomically with each mutation.

## Boundary Constraints

Never use wall time as the sole ordering proof. Specify quorum overlap, conflict resolution and partition behavior.

## Example

```sql
UPDATE inventory SET quantity = :value, version = version + 1
WHERE sku = :sku AND owner_epoch = :epoch AND version = :expected;
```

## Trade-offs

Stronger coordination limits availability during partitions and costs latency during normal operation.

## Verification Signals

Pause writer 4, elect writer 5 and resume writer 4 with a fast clock. Storage must reject writer 4.

## Anti-Patterns

Relying on lease expiry without fencing the protected resource.
