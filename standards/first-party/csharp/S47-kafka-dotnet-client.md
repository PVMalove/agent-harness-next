---
id: S47
title: C# — Kafka Delivery with Confluent.Kafka
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - kafka
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S47.cs.txt
    kind: code
implements:
  - A59
  - A10
related:
  - C06
---
# C# — Kafka Delivery with Confluent.Kafka

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [BR02 · Kafka Replay and External Side Effects](../architecture/brokers/BR02-kafka-replay-and-external-side-effects.md)
- [S19 · EF Core Outbox and Inbox](S19-outbox-inbox-efcore.md)
- [A59 · Event Streaming with Kafka](../architecture/A59-event-streaming-kafka.md)
- [A10 · Outbox, Inbox and Idempotency](../architecture/A10-outbox-inbox-idempotency.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

Confluent.Kafka transports integration events.

- [KF01 · Kafka Idempotent Producer Configuration](../architecture/brokers/kafka/KF01-kafka-idempotent-producer-configuration.md)
- [KF02 · Kafka Consumer Poll and Offset Control](../architecture/brokers/kafka/KF02-kafka-consumer-poll-and-offset-control.md)

## Implementation Rules

1. Use an aggregate key for partition affinity.
2. Await the delivery report before marking an outbox row sent.
3. Commit consumed offsets only through a contiguous prefix of durable
   work per partition.

## Good Example

Disable automatic offset commits. The example processes one record
at a time and stops on failure. Restart from committed progress before
processing later offsets in that partition.

If offset 41 fails while 42 completes, the next committed position
cannot advance past 41.
Replayed work at 42 must encounter its existing inbox entry.

[View C# example for S47](references/S47.cs.txt)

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

Advancing offsets after scheduling an unobserved task or dropping poison
messages silently.

## Verification

Trigger partition revocation with work in flight.
Inspect committed offsets, duplicate effects and recovery by the next
group member.
