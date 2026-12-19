---
id: A53
title: Messaging Transport Selection
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A12
---
# Messaging Transport Selection

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A12 · Messaging and Workflow](A12-messaging-and-workflow.md)
- [BR01 · RabbitMQ Quorum Queues and Majority Loss](brokers/BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [BR02 · Kafka Replay and External Side Effects](brokers/BR02-kafka-replay-and-external-side-effects.md)
- [BR03 · NATS JetStream Pull Consumers and Redelivery](brokers/BR03-nats-jetstream-pull-consumers-and-redelivery.md)

A team selects a messaging transport.

## Normative Rules

1. Choose the transport from ownership, ordering scope, retention,
   replay, acknowledgement and expected throughput.
2. Use in-process calls when there is no process boundary.

## Boundary Constraints

Use Kafka partitions for replayable service events, RabbitMQ exchanges
for routed work, Redis Streams for bounded local jobs and Pub/Sub for
disposable hints.
Use gRPC for a bounded synchronous decision rather than emulating a
request with an unbounded broker wait.

## Example

```text
Rebuild product views from history -> keyed Kafka topic
Deliver a thumbnail job to one worker -> RabbitMQ queue
Refresh a disposable UI badge -> Redis Pub/Sub
```

### Choosing replay semantics

#### Arrange

Specify whether a new subscriber must reconstruct the last day of
changes or only process newly assigned jobs.

#### Exercise the boundary

Add the subscriber after existing consumers finish.
Attempt recovery from a recorded position without disturbing their progress.

#### Inspect the outcome

Check retention, ordering scope and independent consumer positions.
If history is gone, identify the durable source required for rebuilding.

### C08 · Technology Roles Matrix

Identify the write owner and allowed readers.
State durability, ordering, tenant scope, recovery source and behavior
on outage.
Select a supported existing adapter before adding a second library for
the same capability.

### A12 · Messaging and Workflow

When checkout depends on replies, persist the expected phase before
issuing the next command.
Save timeouts with a generation number so obsolete timers cannot cancel
a later phase.

Delay an authorization until after compensation.
Verify the owner reconciles the late result instead of issuing a second
capture.

### Design review

Document ordering scope, retention, replay, throughput and failure semantics.
Choose Kafka for replayable partitions or RabbitMQ for routed tasks.

Use Redis Streams for bounded local work and Pub/Sub for transient hints.
RPC requires a correlation key and deadline.

Disconnect a subscriber for the maximum outage window.
Confirm the promised recovery or documented loss.

| Condition | Choice |
| --- | --- |
| Routed work with acknowledgements | RabbitMQ |
| Partition history and independent replay | Kafka |
| Pull delivery with stream retention | JetStream |

## Trade-offs

Long retention enables new consumers but increases storage and schema
obligations.

## Verification Signals

Pause a consumer, restart it at an older position and inspect duplicate
handling.
Record what is impossible to replay and which snapshot repairs it.

## Anti-Patterns

Selecting a transient channel for a mandatory audit feed.
