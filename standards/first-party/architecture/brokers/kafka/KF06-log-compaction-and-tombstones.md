---
id: KF06
title: Kafka Log Compaction and Tombstones
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kafka]
tier: production
maturity: theory-only
evidence: []
related: [BR02, KF03]
---
# Kafka Log Compaction and Tombstones

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Rebuild a keyed state projection from a
compacted Kafka topic.

### Related mechanisms

- [BR02 · Kafka Replay and External Side Effects](../BR02-kafka-replay-and-external-side-effects.md)
- [KF03 · Kafka Partition Revocation](KF03-consumer-rebalance-and-partition-revocation.md)

## Normative Rules

- Keep stable key bytes and partition
  routing.
- Represent removal with a null value.
- Size tombstone retention for the slowest
  supported rebuild.

## Boundary Constraints

Compaction runs asynchronously.

Older values can coexist with newer records
and offsets can have gaps.

Empty bytes are different from null.

## Example

```text
offset 20: key A, value blue
offset 31: key A, value green
offset 45: key A, null
```

Consume all three records into an empty
store.

Apply changes in partition order.

Remove A on the last record and retain the
consumer checkpoint separately.

### Decision table

| Observation | Action |
| --- | --- |
| Record value is null | Delete projected key |
| Value has zero bytes | Apply the payload contract |

### Operational response

If an existing projection missed the
deletion window, rebuild from a trustworthy
baseline.

Check cleanup.policy for concurrent
time-based deletion.

## Trade-offs

Compaction reduces retained history but
cannot preserve the entire sequence of
business changes.

## Verification Signals

Compare a fresh reconstruction with a
continuously updated projection after
cleaning.

Exercise a consumer paused beyond delete
retention.

### Technical reference

[Kafka Log Compaction and Tombstones — kafka.apache.org](https://kafka.apache.org/41/design/design/)

## Anti-Patterns

Using a compacted topic as a permanent audit
ledger.
