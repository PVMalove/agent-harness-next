---
id: P10
title: Python — Messaging with aio-pika
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - rabbitmq
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P10.py.txt
    kind: code
implements:
  - A10
  - A12
  - A23
related:
  - C06
---
# Python — Messaging with aio-pika

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A10 · Outbox, Inbox and Idempotency](../architecture/A10-outbox-inbox-idempotency.md)
- [A12 · Messaging and Workflow](../architecture/A12-messaging-and-workflow.md)
- [A23 · Reliable Delivery with RabbitMQ](../architecture/A23-message-broker-rabbitmq.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

aio-pika sends durable commands.

- [MQ01 · RabbitMQ Publisher Confirms](../architecture/brokers/rabbitmq/MQ01-rabbitmq-publisher-confirms.md)
- [MQ02 · RabbitMQ Consumer Prefetch](../architecture/brokers/rabbitmq/MQ02-rabbitmq-consumer-prefetch.md)

## Implementation Rules

1. Declare durable exchanges, queues and bindings during resource
   initialization.
2. Use a confirmed channel with mandatory returns, persistent
   delivery and a stable message ID.
3. Bound prefetch per consumer.
4. Commit the inbox effect before ACK.
5. On retry confirm the replacement publication before acknowledging
   the original.

## Good Example

A failed mandatory publish leaves the original work recoverable.
A confirmed replacement can still be followed by an ACK failure, so
both deliveries must carry the same logical ID.
Route an exhausted attempt to the final dead-letter exchange.

[View Python example for P10](references/P10.py.txt)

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
For a consumer, a unique key over consumer and event ID guards the
same transaction as the business effect.

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot
cancel a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a
second capture.

## Anti-Pattern

Turning off confirms and marking the outbox sent immediately after
scheduling a coroutine.

## Verification

Remove a binding, restart the broker and interrupt a consumer
between commit and ACK.
Assert one durable effect.
Inspect prefetch and dead-letter routing on the actual declared
queue.
