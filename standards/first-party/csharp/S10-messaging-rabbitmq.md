---
id: S10
title: C# — RabbitMQ Messaging
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - rabbitmq
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S10.cs.txt
    kind: code
implements:
  - A10
  - A12
  - A23
related:
  - C06
---
# C# — RabbitMQ Messaging

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A10 · Outbox, Inbox and Idempotency](../architecture/A10-outbox-inbox-idempotency.md)
- [A12 · Messaging and Workflow](../architecture/A12-messaging-and-workflow.md)
- [A23 · Reliable Delivery with RabbitMQ](../architecture/A23-message-broker-rabbitmq.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A RabbitMQ adapter publishes and consumes durable commands.

- [MQ01 · RabbitMQ Publisher Confirms](../architecture/brokers/rabbitmq/MQ01-rabbitmq-publisher-confirms.md)
- [MQ02 · RabbitMQ Consumer Prefetch](../architecture/brokers/rabbitmq/MQ02-rabbitmq-consumer-prefetch.md)

## Implementation Rules

1. Declare exchanges, bindings and queue arguments consistently across
   producers and consumers.
2. Await publisher confirms and handle unroutable messages.
3. Acknowledge a delivery only after the local transaction commits.

## Good Example

A consumer writes an inbox key and updates inventory.
If its channel closes before acknowledgement, redelivery sees the
committed key and skips the update.

[View C# example for S10](references/S10.cs.txt)

### Lost delivery acknowledgement

#### Arrange

Use a stable message ID across attempts and persist the consumer key
alongside the business effect.

#### Exercise the boundary

Drop the connection after commit but before acknowledgement.
Deliver the same envelope to another instance.

#### Inspect the outcome

Compare the consumer key, business row and outgoing records.
Only transport attempts increase on replay.

### A10 · Outbox, Inbox and Idempotency

A relay claims committed records with a lease.
On a partial interruption it completes only the processed prefix.
For a consumer, a unique key over consumer and event ID guards the same
transaction as the business effect.

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot cancel
a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a second
capture.

### A23 · Reliable Delivery with RabbitMQ

A mandatory return means routing failed even if the broker confirms
receipt.
Persist the failure or retry schedule.
At the receiver commit the inbox transaction before ACK and limit
outstanding deliveries with prefetch.

Test a missing binding, a lost confirmation, a poison payload and a
restart with unacknowledged work.
Inspect both the business table and the final dead-letter queue.

## Anti-Pattern

Sharing a channel across concurrent publishers without serialization or
assuming confirms imply routing.

## Verification

Break the binding, then disconnect after commit.
Inspect return handling, redelivery count and the number of distinct
inventory effects.
