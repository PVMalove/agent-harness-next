---
id: A12
title: Messaging and Workflow
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A63
---
# Messaging and Workflow

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [BR03 · NATS JetStream Pull Consumers and Redelivery](brokers/BR03-nats-jetstream-pull-consumers-and-redelivery.md)
- [T07 · Flink Event Time and Watermark Progress](technologies/T07-flink-event-time-and-watermark-progress.md)
- [A63 · Distributed Saga and Compensation](A63-distributed-saga-and-compensation.md)

Work crosses a process or service boundary.

- [BR03 · NATS JetStream Pull Consumers and Redelivery](brokers/BR03-nats-jetstream-pull-consumers-and-redelivery.md)

## Normative Rules

1. List each message with its owner, correlation key, business key and
   terminal outcome.
2. Separate commands with a designated receiver from events with zero or
   more subscribers.

## Boundary Constraints

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot cancel
a later phase.

## Example

```json
{"type":"PaymentCaptured","id":"evt-7","workflow":"checkout-8","version":2}
```

### Late workflow reply

#### Arrange

Persist a pending operation and its deadline before publishing the
request.
Correlate the response with this operation.

#### Exercise the boundary

Deliver a timeout and then a success in reverse processing order on two
workers.
Serialize the state transitions.

#### Inspect the outcome

Read terminal state and emitted instructions together.
A late reply may require reconciliation but cannot silently repeat a
completed step.

### S10 · C# — RabbitMQ Messaging

Declare exchanges, bindings and queue arguments consistently across
producers and consumers.
Await publisher confirms and handle unroutable messages.
Acknowledge a delivery only after the local transaction commits.

### P10 · Python — Messaging with aio-pika

Declare durable exchanges, queues and bindings during resource
initialization.
Use a confirmed channel with mandatory returns, persistent delivery and
a stable message ID.
Bound prefetch per consumer.
Commit the inbox effect before ACK.
On retry confirm the replacement publication before acknowledging the
original.

### S11 · C# — Background Services

Keep ExecuteAsync responsible for orchestration.
Create a scope for each batch and pass stoppingToken through waits and
I/O.
Bound pending work before accepting another batch.

## Trade-offs

Choreography limits coupling but makes long compensations hard to trace.

## Verification Signals

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a second
capture.

## Anti-Patterns

Using subscriber execution order as a workflow engine.
