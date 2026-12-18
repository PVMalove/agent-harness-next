---
id: A68
title: Distributed Systems Invariants
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A47
---
# Distributed Systems Invariants

## Scope

A delayed writer can outlive its distributed lease.

## Normative Rules

1. Write the invariant in storage terms.
2. A lease tells a process when to stop.
3. An epoch checked by the protected resource prevents a paused former
   owner from mutating state.

## Boundary Constraints

Use a monotonic generation or revision for write ordering.
Wall time can measure expiry but cannot prove causality.
For quorum reads document replica count, read and write sets, conflict
handling and what a partition permits.

## Example

```sql
UPDATE inventory SET quantity = :value, version = version + 1
WHERE sku = :sku AND owner_epoch = :epoch AND version = :expected;
```

### A stale owner returns

#### Arrange

Grant a worker a lease and pause it beyond expiry.
Allow the next owner to commit a later version of the same resource.

#### Exercise the boundary

Resume the original worker with its earlier authority and attempt a
write.
Simulate a delayed acknowledgement of that attempt.

#### Inspect the outcome

The resource guards the write with current ownership or version
information.
A local clock check before sending is insufficient.

### A47 · Consistency Model

A search result can display delayed availability.
Reservation rechecks the current quantity on the writer.
After accepting a change, expose an operation status or a revision until
the read model catches up.

Pause the projection and submit the same request twice.
Verify that a stale view can never authorize a second debit, reservation
or access grant.

### Design review

Issue monotonically increasing ownership epochs.
Require storage to compare the epoch atomically with each mutation.

Never use wall time as the sole ordering proof.
Specify quorum overlap, conflict resolution and partition behavior.

Pause writer 4, elect writer 5 and resume writer 4 with a fast clock.
Storage must reject writer 4.

## Trade-offs

Stronger coordination limits availability during partitions and costs
latency during normal operation.

## Verification Signals

Resume a stale owner after a long pause and clock jump.
Reject its writes atomically and repeat during a map change.
Check the declared consistency cost with and without partition.

## Anti-Patterns

Relying on lease expiry without fencing the protected resource.
