---
id: C12
title: Common Design Mistakes
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A18
  - A43
---
# Common Design Mistakes

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A18 · Proportionate Reliability](../architecture/A18-proportionate-reliability.md)
- [A43 · Scaling Strategy and Proportionality](../architecture/A43-scaling-strategy-and-proportionality.md)

Review a proposal that changes boundaries, consistency or
infrastructure.

## Implementation Rules

1. Identify the measured constraint first.
2. Check whether a simpler indexed query, bounded batch or isolated
   worker would address it.
3. For every added store or broker name the owner, recovery procedure
   and trigger for removal.

## Good Example

Keep a local read query behind a projection port.
Record the lag and latency limits that would justify a separate read
store.

```yaml
baseline: single_store
trigger: p99_above_250ms_after_index_tuning
experiment: separate_read_projection
rollback: route_reads_to_primary
```

### Choosing delivery guarantees

#### Arrange

Compare dropping an analytics notification with losing a payment
instruction.
Write down who detects each loss.

#### Exercise the boundary

Disable the receiver during a successful local commit.
Identify which facts can be regenerated and which require durable
delivery.

#### Inspect the outcome

Restore the receiver.
Demonstrate the recovery path and quantify unrecoverable effects before
choosing a retry or storage mechanism.

### A18 · Proportionate Reliability

A search view can be rebuilt from committed data.
A session must fail closed if identity cannot be established.
An uncertain payment needs reconciliation using its original identifier.

Disable each dependency separately.
Verify which operations survive, what the user sees, what gets retried
and how operators detect unreconciled work.

### A43 · Scaling Strategy and Proportionality

Fix an unindexed filter or unbounded query before introducing a replica.
Use a projection for a different read shape.
Shard only when a single tuned store cannot satisfy the measured
requirement.

Run the same dataset and arrival profile before and after the change.
Check p99, error rate, saturation, cost and recovery complexity
together.

## Anti-Pattern

Adding shards before measuring contention or promising later
optimization while exposing unbounded lists.

## Verification

Force one dependency outage and a write conflict.
Record the exact outcome and largest blast radius.
Reject an unspecified promise to optimize later or a new distributed
component without a falsifiable requirement.
