---
id: A59
title: Event Streaming with Kafka
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - kafka
tier: highload
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A10
---
# Event Streaming with Kafka

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A10 · Outbox, Inbox and Idempotency](A10-outbox-inbox-idempotency.md)
- [BR02 · Kafka Replay and External Side Effects](brokers/BR02-kafka-replay-and-external-side-effects.md)
- [KF01 · Kafka Idempotent Producer Configuration](brokers/kafka/KF01-kafka-idempotent-producer-configuration.md)
- [KF02 · Kafka Consumer Poll and Offset Control](brokers/kafka/KF02-kafka-consumer-poll-and-offset-control.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)
- [T07 · Flink Event Time and Watermark Progress](technologies/T07-flink-event-time-and-watermark-progress.md)

Independent consumers replay an ordered event history.

## Normative Rules

1. Define event ID, partition key, schema version, consumer group and
   replay horizon.
2. Preserve trace headers.
3. Treat each partition as an independent ordered stream.

## Boundary Constraints

Store the inbox effect before advancing the contiguous processed offset.
A poison event needs a confirmed dead-letter record with original topic,
partition, offset and reason.
Preserve the event ID on replay.

## Example

```text
partition 2: 10 committed, 11 in flight, 12 committed
safe next offset: 11
after 11 commits: 13
```

### A gap in processed offsets

#### Arrange

Read offsets ten through twelve from one partition.
Complete ten and twelve while holding eleven uncommitted.

#### Exercise the boundary

Checkpoint the next unread position and revoke the assignment.
Let a replacement member resume from that position.

#### Inspect the outcome

The replacement starts at eleven.
Processing twelve again must be safe and the durable checkpoint can
advance to thirteen only after both effects exist.

### S47 · C# — Kafka Delivery with Confluent.Kafka

Use an aggregate key for partition affinity.
Await the delivery report before marking an outbox row sent.
Commit consumed offsets only through a contiguous prefix of durable work
per partition.

### P43 · Python — Kafka Consumers and Offsets

Specify the event key and partition ordering contract before selecting a
Python Kafka client.
Disable automatic offset advancement.
Apply the inbox and business operation together.
Store only the next offset after the durable contiguous prefix.

### A10 · Outbox, Inbox and Idempotency

A relay claims committed records with a lease.
On a partial interruption it completes only the processed prefix.
For a consumer, a unique key over consumer and event ID guards the same
transaction as the business effect.

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

## Trade-offs

More partitions increase parallelism but preserve order only within each
partition.

## Verification Signals

Crash before offset commit, force a rebalance and fail the dead-letter
publish.
Verify duplicates are harmless and an unresolved gap stops advancement.

[Catalog evidence, A59](https://github.com/PVMalove/agent-harness-next/issues/834)
Compare the poison record offset with its durable dead-letter outcome.

## Anti-Patterns

Committing the highest completed offset across a gap.
