---
id: KF01
title: Kafka Idempotent Producer Configuration
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [kafka]
tier: production
maturity: theory-only
evidence: []
related: [BR02, KF02, A59]
---
# Kafka Idempotent Producer Configuration

## Scope

Reduce duplicate log entries caused by producer retries.
Separate transport-level idempotence from duplicate application
submissions and external side effects.

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

### Related mechanisms

- [BR02 · Kafka Replay and External Side Effects](../BR02-kafka-replay-and-external-side-effects.md)
- [KF02 · Kafka Consumer Poll and Offset Control](KF02-kafka-consumer-poll-and-offset-control.md)
- [A59 · Event Streaming with Kafka](../../A59-event-streaming-kafka.md)

## Normative Rules

- Enable producer idempotence explicitly and use compatible
  acknowledgement, retry and in-flight settings.
- Choose stable partition keys for ordered records.
- Bound delivery time and outstanding producer memory.
- Observe completion before changing the outbox state.

## Boundary Constraints

Producer sequence tracking suppresses retry duplicates within the
protocol guarantee.
A new application send of the same business event can still
append another record.
The durability of all acknowledgements depends on the in-sync
replica set and topic policy.

## Example

```properties
enable.idempotence=true
acks=all
max.in.flight.requests.per.connection=5
delivery.timeout.ms=120000
request.timeout.ms=30000
linger.ms=5
```

These example properties target the Java producer.
Keep retries enabled and the maximum in-flight count at or below
five for this mode.
Delivery timeout must accommodate request timeout and linger.
Check the equivalents in the deployed client.

### Diagnostics

Inspect resolved producer configuration at startup without
exposing credentials.
Delay broker responses and force a leader change.
Compare delivery callbacks, record key order and retried batches.
Monitor buffer waits independently from broker latency.

### Operational response

On an ambiguous send result keep the application event identity
stable.
Reconcile the durable source row and replay only through its
normal delivery owner.
A restarted producer cannot infer external business completion
from local sequence numbers.

## Trade-offs

More batching improves throughput but adds delay at low volume.
A longer delivery window can absorb brief elections while
increasing the lifetime of pending work.
Require sufficient lease time or renew claims safely.

## Verification Signals

- Check per-key order, delivery errors, queued bytes, retries and
  outbox age.
- Submit the same application event twice deliberately and verify
  the consumer still protects its effect.
- Test incompatible settings at startup.

### Reference

[Kafka Idempotent Producer Configuration — technical documentation](https://kafka.apache.org/41/configuration/producer-configs/)

## Anti-Patterns

- Assuming producer idempotence provides exactly one database
  write.
- Marking an event delivered when it only entered the local
  accumulator.
