---
id: FL01
title: Flink Checkpoint Recovery
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [flink]
tier: production
maturity: theory-only
evidence: []
related: [KF04, T07]
---
# Flink Checkpoint Recovery

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Recover stateful Flink operators and source
positions after task failure.

### Related mechanisms

- [KF04 · Kafka Transactions and Committed Reads](../../brokers/kafka/KF04-transactions-and-read-committed.md)
- [T07 · Flink Event Time and Watermark Progress](../T07-flink-event-time-and-watermark-progress.md)

## Normative Rules

- Enable periodic checkpoints on durable
  storage.
- Give stateful operators stable identifiers.
- Verify source replay and sink commit
  capabilities independently.

## Boundary Constraints

A completed checkpoint captures consistent
managed state.

External effects need a compatible
transactional sink or idempotent destination.

Watermarks serve a different purpose.

## Example

```text
env.enableCheckpointing(30000L);
stream.keyBy(Event::account)
    .process(new BalanceProcessor()).uid("balances-v1");
```

Start a keyed sum fixture with replayable
input.

Wait for a completed checkpoint and append
more events.

Terminate a task before the next checkpoint
finishes.

### Decision table

| Observation | Action |
| --- | --- |
| Source can replay and sink deduplicates | Compare recovered effects |
| Sink has no replay protection | Reconcile before resuming output |

### Operational response

Inspect checkpoint duration, alignment and
failed uploads.

Restore from the last completed state and
observe replay from saved positions.

## Trade-offs

Frequent snapshots reduce replay length but
increase storage traffic and coordination
cost.

## Verification Signals

Compare each recovered balance with an
independent input sum.

Count external duplicates after a sink failure
separately.

### Technical reference

[Flink Checkpoint Recovery — nightlies.apache.org](https://nightlies.apache.org/flink/flink-docs-stable/docs/ops/state/checkpoints/)

## Anti-Patterns

Assuming checkpoint completion rolls back a
request to an unrelated HTTP service.
