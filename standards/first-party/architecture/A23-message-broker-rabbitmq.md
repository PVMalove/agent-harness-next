---
id: A23
title: Reliable Delivery with RabbitMQ
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - rabbitmq
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A10
---
# Reliable Delivery with RabbitMQ

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [BR01 · RabbitMQ Quorum Queues and Majority Loss](brokers/BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [A10 · Outbox, Inbox and Idempotency](A10-outbox-inbox-idempotency.md)

A broker transports commands that must survive restart.

- [BR01 · RabbitMQ Quorum Queues and Majority Loss](brokers/BR01-rabbitmq-quorum-queues-and-majority-loss.md)

- [MQ01 · RabbitMQ Publisher Confirms](brokers/rabbitmq/MQ01-rabbitmq-publisher-confirms.md)
- [MQ02 · RabbitMQ Consumer Prefetch](brokers/rabbitmq/MQ02-rabbitmq-consumer-prefetch.md)
- [MQ03 · RabbitMQ Dead-Letter Routing](brokers/rabbitmq/MQ03-rabbitmq-dead-letter-routing.md)

## Normative Rules

1. Specify exchange type, binding key, queue durability,
   dead-letter routing and retry stages.
2. Define the producer confirmation boundary independently from
   the consumer acknowledgement boundary.

## Boundary Constraints

A mandatory return means routing failed even if the broker
confirms receipt.
Persist the failure or retry schedule.
At the receiver commit the inbox transaction before ACK and limit
outstanding deliveries with prefetch.

## Example

```text
publish mandatory -> returned -> keep pending and alert
publish mandatory -> routed and confirmed -> mark delivered
consume -> commit inbox and effect -> ACK
```

### Unroutable publication

#### Arrange

Publish a uniquely identified message with mandatory routing to a
test exchange.
Remove its queue binding first.

#### Exercise the boundary

Observe the returned message separately from publisher
confirmation.
Keep the source record eligible for repair.

#### Inspect the outcome

Restore the binding and replay with the original identity.
Confirm the intended queue receives the message and the source
completion is recorded.

### S10 · C# — RabbitMQ Messaging

Declare exchanges, bindings and queue arguments consistently
across producers and consumers.
Await publisher confirms and handle unroutable messages.
Acknowledge a delivery only after the local transaction commits.

### P10 · Python — Messaging with aio-pika

Declare durable exchanges, queues and bindings during resource
initialization.
Use a confirmed channel with mandatory returns, persistent
delivery and a stable message ID.
Bound prefetch per consumer.
Commit the inbox effect before ACK.
On retry confirm the replacement publication before acknowledging
the original.

## Trade-offs

Confirmation batches improve throughput but increase outstanding
delivery state.

## Verification Signals

Test a missing binding, a lost confirmation, a poison payload and
a restart with unacknowledged work.
Inspect both the business table and the final dead-letter queue.

## Anti-Patterns

Treating a successful socket write as delivery.
