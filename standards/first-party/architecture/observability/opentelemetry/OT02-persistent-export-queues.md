---
id: OT02
title: OpenTelemetry Persistent Export Queues
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [opentelemetry]
tier: production
maturity: theory-only
evidence: []
related: [MT05, OB01]
---
# OpenTelemetry Persistent Export Queues

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Retain queued telemetry across a Collector
restart during an exporter outage.

### Related mechanisms

- [MT05 · Prometheus Remote Write Backpressure](../prometheus/MT05-remote-write-backpressure.md)
- [OB01 · OpenTelemetry Collector Backpressure and Loss](../OB01-opentelemetry-collector-backpressure-and-loss.md)

## Normative Rules

- Enable a supported storage extension and
  register it in the service.
- Mount a durable writable volume.
- Bound retries, queue capacity and storage
  use.

## Boundary Constraints

Persistence covers accepted queued items.

It cannot recover events dropped before enqueue
or guarantee exactly-once delivery after an
uncertain acknowledgement.

## Example

```yaml
extensions:
  file_storage: {directory: /var/lib/otel/queue}
exporters:
  otlphttp/backend:
    endpoint: https://example.invalid
    sending_queue: {storage: file_storage}
```

Merge the fragment into a distribution with
file_storage.

Add file_storage to service.extensions and the
exporter to the trace pipeline.

Use a controlled test receiver.

### Decision table

| Observation | Action |
| --- | --- |
| Receiver down with disk available | Buffer within the retry budget |
| Storage unavailable | Account for rejected telemetry |

### Operational response

Block export, then restart with the same
volume.

Observe queue size, enqueue failures and disk
use.

Restore the receiver before retries expire.

## Trade-offs

Durable buffering adds I/O and creates another
location containing potentially sensitive
telemetry.

## Verification Signals

Compare sent span IDs with received IDs after
restart.

Report duplicates and gaps separately.

### Technical reference

[OpenTelemetry Persistent Export Queues — opentelemetry.io](https://opentelemetry.io/docs/collector/resiliency/)

## Anti-Patterns

Placing the queue on a disposable container
filesystem.
