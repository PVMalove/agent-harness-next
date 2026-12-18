---
id: A53
title: Messaging Transport Selection
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A12]
---
# Messaging Transport Selection

## Scope

A team selects a messaging transport.

## Normative Rules

1. Document ordering scope, retention, replay, throughput and failure semantics.
2. Choose Kafka for replayable partitions or RabbitMQ for routed tasks.

## Boundary Constraints

Use Redis Streams for bounded local work and Pub/Sub for transient hints. RPC requires a correlation key and deadline.

## Example

```text
Rebuild product views from history -> keyed Kafka topic
Deliver a thumbnail job to one worker -> RabbitMQ queue
Refresh a disposable UI badge -> Redis Pub/Sub
```

## Trade-offs

Long retention enables new consumers but increases storage and schema obligations.

## Verification Signals

Disconnect a subscriber for the maximum outage window. Confirm the promised recovery or documented loss.

## Anti-Patterns

Selecting a transient channel for a mandatory audit feed.
