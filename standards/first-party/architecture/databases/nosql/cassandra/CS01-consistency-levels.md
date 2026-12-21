---
id: CS01
title: Cassandra Consistency Levels
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [cassandra]
tier: production
maturity: theory-only
evidence: []
related: [SD04, T03]
---
# Cassandra Consistency Levels

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Choose acknowledgement levels for Cassandra
reads and writes within one data center.

### Related mechanisms

- [SD04 · Regional Disaster Recovery and Write Fencing](../../../system-design/SD04-regional-disaster-recovery-and-write-fencing.md)
- [T03 · Cassandra Partition Keys and Clustering Order](../../../technologies/T03-cassandra-partition-keys-and-clustering-order.md)

## Normative Rules

- Record replication factor per data
  center.
- Configure the local data center on the
  driver.
- Select consistency separately for each
  operation.

## Boundary Constraints

For local replication factor three,
LOCAL_QUORUM requires two local replicas.

Overlap does not serialize concurrent
updates or guarantee immediate visibility
across regions.

## Example

```text
CONSISTENCY LOCAL_QUORUM;
SELECT status FROM app.orders WHERE id = 42;
```

In cqlsh use an integer partition key and
an isolated three-replica fixture.

Write a new value locally.

Stop one replica and repeat the read from
the same data center.

### Decision table

| Observation | Action |
| --- | --- |
| One local replica down out of three | Verify quorum still responds |
| Two replicas down | Reject requests requiring a local majority |

### Operational response

Inspect unavailable responses separately
from timeouts.

Recover replica health before relaxing any
consistency contract.

## Trade-offs

Local quorum avoids remote acknowledgement
latency.

A disconnected remote region may still
serve stale values.

## Verification Signals

Remove a second replica and confirm local
quorum becomes unavailable.

Recover and reconcile the last accepted
version.

### Technical reference

[Cassandra Consistency Levels — cassandra.apache.org](https://cassandra.apache.org/doc/latest/cassandra/architecture/dynamo.html)

## Anti-Patterns

Using replica overlap as a substitute for a
conditional state transition.
