---
id: KF04
title: Kafka Transactions and Committed Reads
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kafka]
tier: production
maturity: theory-only
evidence: []
related: [KF01, KF03]
---
# Kafka Transactions and Committed Reads

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Publish transformed records and advance
input offsets within one Kafka transaction.

### Related mechanisms

- [KF01 · Kafka Idempotent Producer Configuration](KF01-kafka-idempotent-producer-configuration.md)
- [KF03 · Kafka Partition Revocation](KF03-consumer-rebalance-and-partition-revocation.md)

## Normative Rules

- Give each live producer a distinct
  transactional ID stable across restarts.
- Disable consumer auto commit.
- Configure downstream
  isolation.level=read_committed.

## Boundary Constraints

A Kafka transaction covers participating
Kafka records and offsets.

An HTTP call or independent database commit
stays outside this boundary.

## Example

```text
producer.beginTransaction();
producer.send(output);
producer.sendOffsetsToTransaction(nextOffsets, consumer.groupMetadata());
producer.commitTransaction();
```

Initialize transactions before the loop.

Use the next offset for each processed
partition.

Abort a recoverable failed batch and reset
input position before reprocessing.

### Decision table

| Observation | Action |
| --- | --- |
| Recoverable batch failure | Abort and reset positions |
| Producer fenced | Close the stale instance |

### Operational response

Close a fenced producer.

Inspect open transactions if committed
readers stall behind the last stable
offset.

Respect transaction timeouts.

## Trade-offs

Atomic visibility simplifies Kafka
pipelines but long transactions delay
unrelated later records in affected
partitions.

## Verification Signals

Crash before commit and verify the aborted
output stays invisible to committed
readers.

Restart and confirm one committed result.

### Technical reference

[Kafka Transactions and Committed Reads — kafka.apache.org](https://kafka.apache.org/41/javadoc/org/apache/kafka/clients/producer/KafkaProducer.html)

## Anti-Patterns

Continuing with a producer after another
instance has fenced it.
