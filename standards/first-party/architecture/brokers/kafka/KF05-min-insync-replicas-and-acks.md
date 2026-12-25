---
id: KF05
title: Kafka In-Sync Replica Thresholds
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kafka]
tier: production
maturity: theory-only
evidence: []
related: [BR02, KF01]
---
# Kafka In-Sync Replica Thresholds

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Specify the minimum replica
availability for a durable Kafka
producer.

### Related mechanisms

- [BR02 · Kafka Replay and External Side Effects](../BR02-kafka-replay-and-external-side-effects.md)
- [KF01 · Kafka Idempotent Producer Configuration](KF01-kafka-idempotent-producer-configuration.md)

## Normative Rules

- Record the replication factor and
  effective topic override.
- Require acks=all on the producer.
- Distribute replicas across failure
  domains.

## Boundary Constraints

The minimum is an admission threshold.

With all acknowledgements the leader
waits for the current in-sync set,
which can exceed the minimum.

## Example

```text
replication.factor=3
min.insync.replicas=2
acks=all
```

Create three replicas and apply the
topic minimum separately from the
producer setting.

Remove one follower and wait for the
ISR to shrink.

Test another write.

### Decision table

| Observation | Action |
| --- | --- |
| Three replicas in sync | Wait for all three |
| Only one replica in sync | Reject writes requiring two |

### Operational response

Inspect under-replicated partitions and
ISR changes.

Restore follower capacity before
considering any deliberate reduction in
durability.

## Trade-offs

A higher minimum rejects more writes
during failures but limits exposure to
a single surviving copy.

## Verification Signals

Reduce the ISR to one in a fixture and
expect a write error.

Reconcile ambiguous delivery by record
identity after recovery.

### Technical reference

[Kafka In-Sync Replica Thresholds — kafka.apache.org](https://kafka.apache.org/41/configuration/topic-configs/)

## Anti-Patterns

Counting configured replicas as
synchronized copies.
