---
id: MT05
title: Prometheus Remote Write Backpressure
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [prometheus]
tier: production
maturity: theory-only
evidence: []
related: [MT03, OB01]
---
# Prometheus Remote Write Backpressure

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Recover a Prometheus remote write destination
after slow responses or a network outage.

### Related mechanisms

- [MT03 · Prometheus Label Cardinality Control](MT03-label-cardinality-control.md)
- [OB01 · OpenTelemetry Collector Backpressure and Loss](../OB01-opentelemetry-collector-backpressure-and-loss.md)

## Normative Rules

- Track pending samples, send throughput and the
  highest sent timestamp.
- Set queue bounds against memory limits.
- Budget catch-up throughput above ingestion.

## Boundary Constraints

A full shard queue can stall reading from the
write-ahead log.

The log provides finite replay history.

Queue capacity alone cannot absorb an arbitrary
outage.

## Example

```yaml
queue_config:
  capacity: 10000
  max_samples_per_send: 2000
  max_shards: 8
```

Place this fragment under a test remote_write
destination.

At 10,000 samples per second a minute adds 600,000
samples.

Sending 15,000 per second drains that backlog in
about two minutes.

### Decision table

| Observation | Action |
| --- | --- |
| Send rate above ingestion | Estimate time to catch up |
| Send rate below ingestion | Restore capacity or reduce incoming volume |

### Operational response

Separate retryable failures from rejected samples.

Check receiver limits before increasing
concurrency.

Compare local and remote timestamps after
recovery.

## Trade-offs

Larger queues absorb bursts but increase memory
per shard and delay failure visibility.

## Verification Signals

Throttle the receiver and restore capacity.

Verify the oldest backlog clears without crossing
the retention horizon.

### Technical reference

[Prometheus Remote Write Backpressure — prometheus.io](https://prometheus.io/docs/practices/remote_write/)

## Anti-Patterns

Increasing max_shards against an already saturated
receiver.
