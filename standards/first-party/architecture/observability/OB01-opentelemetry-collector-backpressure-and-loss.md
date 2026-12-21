---
id: OB01
title: OpenTelemetry Collector Backpressure and Loss
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [opentelemetry]
tier: highload
maturity: theory-only
evidence: []
related:
  - A36
---
# OpenTelemetry Collector Backpressure and Loss

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A36 · Local Observability Stack](../A36-local-observability-stack.md)
- [OB02 · Trace Sampling and Distributed Collector Routing](OB02-trace-sampling-and-distributed-collector-routing.md)
- [OB03 · Multiwindow SLO Burn Rate Alerts](OB03-multiwindow-slo-burn-rate-alerts.md)
- [OT02 · OpenTelemetry Persistent Export Queues](opentelemetry/OT02-persistent-export-queues.md)

Telemetry volume can exceed exporter capacity when a
backend slows or disappears.
Define the loss and recovery budget for each signal
without allowing telemetry to exhaust application
resources.

## Normative Rules

- The operator must identify each receiver, processor,
  queue and exporter in the active pipeline.
- Bound memory, queue capacity and retry duration.
- State which data can be dropped and which requires a
  separate durable audit path.
- Monitor the collector independently of its primary
  export destination.

## Boundary Constraints

A sending queue protects only data admitted to that
queue.
Application buffers, refused batches and failed receivers
can lose data earlier.
A persistent queue can survive process restart only when
its storage survives and remains usable.
It does not provide end-to-end exactly-once delivery.

## Example

```text
input = 200 batches per second, queue initially empty
free queue slots = 12000 batches, backend accepts zero
estimated time to fill = 60 seconds
recovered export = 300 batches per second
```

The net drain rate is 100 batches per second while input
continues.
A full queue needs about 120 seconds to drain in this
simplified model.
Verify the configured queue unit and batch size
distribution before converting slots to bytes or records.

### Failure exercise

Disconnect the exporter from a test backend.
Drive normal and peak input.
Observe queue occupancy, receiver refusals, retry
attempts, memory and process restarts.
Restart one collector with queued data and compare
persistent and memory-only configurations.

### Recovery and acceptance

Restore the backend with constrained throughput.
Protect current traffic while draining historical data.
Reconcile distinct test record IDs to distinguish loss
from duplicate delivery.
Check disk cleanup and storage permissions before
resuming normal traffic.

## Trade-offs

Larger queues absorb longer incidents but increase memory
or disk pressure and delay visibility.
Persistent buffers require storage lifecycle management.
A separate audit log avoids treating sampled
observability traffic as a durable business ledger.

## Verification Signals

- Track accepted, refused, exported and failed records by
  signal.
- Alert before estimated exhaustion and use an
  independent heartbeat to detect a missing collector.
- Compare application latency with export healthy and
  completely blocked.

### Technical reference

[OpenTelemetry Collector Backpressure and Loss — source documentation](https://opentelemetry.io/docs/collector/resiliency/)

## Anti-Patterns

- Sizing a batch queue as if every entry were one span.
- Sending the only collector failure alert through the
  failed exporter.
