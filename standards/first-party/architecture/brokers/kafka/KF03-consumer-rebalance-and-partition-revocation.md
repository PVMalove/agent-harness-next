---
id: KF03
title: Kafka Partition Revocation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kafka]
tier: production
maturity: theory-only
evidence: []
related: [KF02, KF04]
---
# Kafka Partition Revocation

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Transfer Kafka partitions while asynchronous
workers still hold records.

### Related mechanisms

- [KF02 · Kafka Consumer Poll and Offset Control](KF02-kafka-consumer-poll-and-offset-control.md)
- [KF04 · Kafka Transactions and Committed Reads](KF04-transactions-and-read-committed.md)

## Normative Rules

- Track a contiguous completion position per
  partition.
- Stop dispatch to revoked partitions.
- Fence stale completion callbacks with an
  assignment epoch.

## Boundary Constraints

Revocation can cover part of an assignment.

A lost partition may already belong to
another consumer.

A late offset commit can fail.

## Example

```text
assigned epoch 7: offsets 40, 41, 42
durable: 40, 42
next safe offset: 41
```

Delay record 41 and start a second consumer.

During revocation drain within the poll
budget.

Commit only the safe position while
ownership permits it.

### Decision table

| Observation | Action |
| --- | --- |
| Partition revoked | Drain only work still owned |
| Partition lost | Discard stale commit attempts |

### Operational response

On loss discard local ownership and
reconcile in-flight effects by durable event
ID.

Continue polling for retained partitions.

## Trade-offs

Long drains reduce duplicate delivery but
increase group disruption.

Short drains need stronger replay
protection.

## Verification Signals

Release the delayed callback after
reassignment.

Check it cannot advance the new owner's
position or duplicate an external effect.

### Technical reference

[Kafka Partition Revocation — kafka.apache.org](https://kafka.apache.org/41/javadoc/org/apache/kafka/clients/consumer/ConsumerRebalanceListener.html)

## Anti-Patterns

Committing the largest completed offset plus
one across a gap.
