---
id: BR01
title: RabbitMQ Quorum Queues and Majority Loss
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [rabbitmq]
tier: highload
maturity: theory-only
evidence: []
related:
  - A23
---
# RabbitMQ Quorum Queues and Majority Loss

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [BR02 · Kafka Replay and External Side Effects](BR02-kafka-replay-and-external-side-effects.md)
- [BR03 · NATS JetStream Pull Consumers and Redelivery](BR03-nats-jetstream-pull-consumers-and-redelivery.md)

A durable work queue must survive a broker failure.
Separate the replication guarantee for a confirmed
publication from routing, consumer acknowledgement
and completion of the business operation.

See [A23 · Reliable Delivery with RabbitMQ](../A23-message-broker-rabbitmq.md).

- [MQ01 · RabbitMQ Publisher Confirms](rabbitmq/MQ01-rabbitmq-publisher-confirms.md)
- [MQ02 · RabbitMQ Consumer Prefetch](rabbitmq/MQ02-rabbitmq-consumer-prefetch.md)
- [MQ03 · RabbitMQ Dead-Letter Routing](rabbitmq/MQ03-rabbitmq-dead-letter-routing.md)

## Normative Rules

- The operator must place voting members across
  independent failure domains.
- The producer must track publisher confirms and
  mandatory returns separately.
- The consumer must record its inbox key and business
  effect before acknowledging delivery.
- The service must bound local buffers when confirms
  stall.

## Boundary Constraints

Three voting members require two for a majority.
Losing one member leaves the queue able to make
progress if the remaining members can communicate.
A minority cannot safely accept new replicated work.
Replication cannot protect against an operator
deleting the queue.

## Example

```text
queue members = node A, node B, node C
producer -> exchange -> quorum queue -> consumer
outbox state = pending until routing and confirm checks pass
```

Use a durable test queue declared with x-queue-type
set to quorum.
Inspect actual membership after declaration.
Verify the intended binding with a probe message.
Keep its application ID stable when a connection
closes before the confirm arrives.

### Failure exercise

Isolate the current leader from the other two members
in a test cluster.
Record confirm latency during election.
Next isolate a second member so that no pair can
communicate.
Observe pending outbox age and publisher memory.

### Recovery and acceptance

Restore communication and wait for a functioning
majority.
Resume publishing gradually.
Reconcile unknown confirms by message ID and inspect
the consumer ledger.
Confirmed records must survive the tested minority
loss and duplicates must have one business effect.

## Trade-offs

Additional replicas increase storage and network
traffic.
Spreading them across distant sites increases
confirmation latency.
More consumer concurrency cannot repair loss of a
broker majority.

## Verification Signals

- Track member health, unavailable queues,
  outstanding confirms, oldest unacknowledged
  delivery and redelivery rate.
- Verify a failed route independently of a leader
  change.
- Check catch-up before retiring another node.

### Technical reference

[RabbitMQ Quorum Queues and Majority Loss — source documentation](https://www.rabbitmq.com/docs/quorum-queues)

## Anti-Patterns

- Counting cluster nodes without checking membership
  of the actual queue.
- Deleting and recreating a temporarily unavailable
  queue to restore an empty endpoint.
