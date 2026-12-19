---
id: KF02
title: Kafka Consumer Poll and Offset Control
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kafka]
tier: production
maturity: theory-only
evidence: []
related: [BR02, KF01, T07]
---
# Kafka Consumer Poll and Offset Control

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Manage partition progress when processing time can exceed the
consumer polling budget.
Coordinate completion, heartbeats and assignment changes
without committing unfinished work.

### Related mechanisms

- [BR02 · Kafka Replay and External Side Effects](../BR02-kafka-replay-and-external-side-effects.md)
- [KF01 · Kafka Idempotent Producer Configuration](KF01-kafka-idempotent-producer-configuration.md)
- [T07 · Flink Event Time and Watermark Progress](../../technologies/T07-flink-event-time-and-watermark-progress.md)

## Normative Rules

- Disable automatic offset commits for durable side effects.
- Track completion per assigned partition.
- Limit records delivered by each poll and bound any
  additional worker queue.
- Keep consumer operations on the supported owning thread.

## Boundary Constraints

The maximum poll interval limits time between polls for
group-managed processing.
A live heartbeat alone does not make indefinite processing
safe. max.poll.records limits returned records but does not
directly bound bytes already fetched by the client.

## Example

```properties
enable.auto.commit=false
max.poll.records=100
max.poll.interval.ms=300000
auto.offset.reset=none
```

The example targets Java clients.
With serial handling at two seconds per record a full batch
can consume 200 seconds before commit or delay.
Calculate a worst credible batch duration separately.
The reset policy requires explicit handling of missing
offsets.

### Diagnostics

Watch time between polls, records lag, commit failures and
assignment churn.
Pause intake from saturated partitions while continuing
required polling.
Include records already buffered by the application in the
memory budget.

### Operational response

On revocation stop dispatch for the affected assignment.
Commit only the next safe position while still authorized.
If ownership is lost, let the new member resume from
committed progress.
Fence late effects with an assignment generation or sink
version.

## Trade-offs

Larger polls improve amortization but increase recovery work.
Parallel handlers require a gap tracker and can change
business ordering.
A longer poll interval can delay recovery of a wedged worker.

## Verification Signals

- Force a rebalance during processing and inspect committed
  positions for each partition.
- Verify replay of unfinished data and deduplication of
  previously completed work.
- Test the no-offset startup policy explicitly.

### Reference

[Kafka Consumer Poll and Offset Control — technical documentation](https://kafka.apache.org/41/configuration/consumer-configs/)

## Anti-Patterns

- Committing the position returned by poll before processing.
- Extending the heartbeat timeout to hide a blocked
  processing loop.
