---
id: BR02
title: Kafka Replay and External Side Effects
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [kafka]
tier: highload
maturity: theory-only
evidence: []
related:
  - A59
---
# Kafka Replay and External Side Effects

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A59 · Event Streaming with Kafka](../A59-event-streaming-kafka.md)
- [BR01 · RabbitMQ Quorum Queues and Majority Loss](BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [KF01 · Kafka Idempotent Producer Configuration](kafka/KF01-kafka-idempotent-producer-configuration.md)
- [KF02 · Kafka Consumer Poll and Offset Control](kafka/KF02-kafka-consumer-poll-and-offset-control.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](../technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)
- [T07 · Flink Event Time and Watermark Progress](../technologies/T07-flink-event-time-and-watermark-progress.md)

An event stream feeds a relational projection and
downstream events.
The design must explain what happens when processing
succeeds but the consumer loses its partition before
recording progress.

## Normative Rules

- The consumer must disable automatic progress
  advancement when application work can lag polling.
- Each partition must track the first unfinished
  position.
- A database sink must protect repeated writes using a
  stable event identity or an atomic source checkpoint.
- The owner must retain deduplication state for the
  supported replay horizon.

## Boundary Constraints

Kafka transactions can coordinate consumed offsets and
produced Kafka records.
An independent SQL commit is outside that atomic boundary.
A transactional producer cannot prevent a repeated
external request.
Use a destination transaction with an inbox and an
outbox when the sink owns outgoing effects.

## Example

```text
partition 4 reads offsets 100, 101, 102
durable effects = 100 and 102 next safe position = 101
replay = 101 followed by duplicate 102
```

The completed prefix ends at 100.
Do not commit 103 until 101 has a durable outcome.
Track positions independently across assignments.
If a record is quarantined, persist the original key,
reason and recovery ownership before advancing under
that policy.

### Failure exercise

Kill a consumer after the database commits but before
offset commit.
Start its replacement and replay the same records.
Then force a rebalance with concurrent handlers and a
slow write on the revoked partition.

### Recovery and acceptance

Stop dispatch to revoked partitions.
Fence late writes or make the sink reject stale
revisions.
The new owner resumes from committed progress.
Compare final projection versions and outbound event
keys with an uninterrupted control run.

| Condition | Choice |
| --- | --- |
| Rebuild a view | Replay from checkpoint |
| Duplicate external command | Durable idempotency key |
| Kafka output plus offsets | Kafka transaction |

## Trade-offs

Serial processing simplifies ordered updates.
Concurrent work requires tracking gaps and can violate
business ordering even if offset commits are correct.
Serialize dependent operations by key or enforce a
revision check at the sink.

## Verification Signals

- Monitor per-partition lag, oldest incomplete record
  age, duplicate attempts and sink conflicts.
- Rebuild into an isolated target before replaying live
  business actions.
- Verify that the replay horizon fits topic retention.

### Technical reference

[Kafka Replay and External Side Effects — source documentation](https://kafka.apache.org/41/design/design/)

## Anti-Patterns

- Committing the highest completed offset plus one
  despite a gap.
- Replaying a notification stream directly into an
  external sender without protecting recipient effects.
