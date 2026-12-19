---
id: T07
title: Flink Event Time and Watermark Progress
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [flink]
tier: highload
maturity: theory-only
evidence: []
related:
  - A59
---
# Flink Event Time and Watermark Progress

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A59 · Event Streaming with Kafka](../A59-event-streaming-kafka.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](T06-postgresql-logical-decoding-and-cdc-checkpoints.md)
- [BR02 · Kafka Replay and External Side Effects](../brokers/BR02-kafka-replay-and-external-side-effects.md)
- [FL01 · Flink Checkpoint Recovery](flink/FL01-checkpoint-recovery.md)

Use event time when window membership depends on the
source timestamp.
Decide how to report incomplete intervals, accept
delayed records and update already published results
before choosing a watermark strategy.

## Normative Rules

- The source must extract a timestamp in a documented
  unit and time zone.
- Select an out-of-order allowance from measured arrival
  delay.
- Configure idle input detection only where quiet
  partitions can safely stop holding back the watermark.
- Define the treatment of late data separately.

## Boundary Constraints

For a multi-input operator the slowest active input can
limit progress.
Marking an input idle lets other inputs advance.
A resumed partition may then send events behind the
current watermark.
A watermark is a progress estimate and does not prove
completeness.

## Example

```text
assign event timestamps at the source
apply bounded out-of-orderness of 5 seconds
mark inputs idle after 60 seconds without records
key by account -> one-minute event-time windows
publish by account, window start and result revision
```

The durations are examples.
Configure WatermarkStrategy.forBoundedOutOfOrderness, a
timestamp assigner and withIdleness on the source where
partition progress is visible.
Set allowed lateness on the window operator and route
records beyond policy to a monitored side output.

### Implementation details

Feed two partitions with different event delays.
Stop the slower partition until the idle timeout passes.
Resume it first with a record inside the correction
horizon and then with one outside it.
Inspect the watermark at the source and operator.

### Recovery procedure

For a retriggered window upsert the corrected value
using a stable window key.
Avoid adding the whole updated total to the prior total.
Reprocess quarantined input through a versioned
correction job.
Preserve checkpoint compatibility when changing operator
state.

## Trade-offs

Longer lateness retains more state and increases
checkpoint work.
Shorter delays improve initial freshness but increase
corrections.
Skewed keys can dominate one task even when watermark
progress appears healthy.

## Verification Signals

- Track watermark delay, idle transitions, late records,
  state size, checkpoint duration and sink revisions.
- Restart from a checkpoint and compare the final window
  totals with a batch calculation over the same accepted
  records.

### Technical reference

[Flink Event Time and Watermark Progress — source documentation](https://nightlies.apache.org/flink/flink-docs-stable/docs/dev/datastream/event-time/generating_watermarks/)

## Anti-Patterns

- Equating ingestion time with event time.
- Advancing progress using the fastest input or silently
  dropping a resumed partition's delayed records.
