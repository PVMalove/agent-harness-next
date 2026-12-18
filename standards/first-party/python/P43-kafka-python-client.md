---
id: P43
title: Python — Kafka Consumers and Offsets
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - kafka
tier: highload
maturity: theory-only
evidence: []
implements:
  - A59
  - A10
related:
  - C06
---
# Python — Kafka Consumers and Offsets

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [BR02 · Kafka Replay and External Side Effects](../architecture/brokers/BR02-kafka-replay-and-external-side-effects.md)
- [T07 · Flink Event Time and Watermark Progress](../architecture/technologies/T07-flink-event-time-and-watermark-progress.md)
- [A59 · Event Streaming with Kafka](../architecture/A59-event-streaming-kafka.md)
- [A10 · Outbox, Inbox and Idempotency](../architecture/A10-outbox-inbox-idempotency.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A Python consumer processes a Kafka partition.

This design has no verified implementation in the reference set.
Test it before adoption.

- [KF02 · Kafka Consumer Poll and Offset Control](../architecture/brokers/kafka/KF02-kafka-consumer-poll-and-offset-control.md)

## Implementation Rules

1. Specify the event key and partition ordering contract before
   selecting a Python Kafka client.
2. Disable automatic offset advancement.
3. Apply the inbox and business operation together.
4. Store only the next offset after the durable contiguous prefix.

## Good Example

Disable automatic commits. Use the serial example only when every
earlier record in that partition has a durable outcome.

A worker may parallelize different partitions.
Within a partition a completed later record cannot advance past
unfinished work.
Confirm a dead-letter write with source coordinates before skipping a
poison message.

[View Python example for P43](references/P43.py.txt)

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

### A59 · Event Streaming with Kafka

Store the inbox effect before advancing the contiguous processed offset.
A poison event needs a confirmed dead-letter record with original topic,
partition, offset and reason.
Preserve the event ID on replay.

Crash before offset commit, force a rebalance and fail the dead-letter
publish.
Verify duplicates are harmless and an unresolved gap stops advancement.

### A10 · Outbox, Inbox and Idempotency

A relay claims committed records with a lease.
On a partial interruption it completes only the processed prefix.
For a consumer, a unique key over consumer and event ID guards the same
transaction as the business effect.

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

### Review against A59

Define event ID, partition key, schema version, consumer group and
replay horizon.
Preserve trace headers.
Treat each partition as an independent ordered stream.

More partitions increase parallelism but preserve order only within each
partition.

## Anti-Pattern

Committing the end of a fetched batch when an earlier record still runs.

## Verification

Force a rebalance immediately after database commit.
Check redelivery produces one effect and no offset gap.
Simulate a failed dead-letter send and inspect the retained offset.
