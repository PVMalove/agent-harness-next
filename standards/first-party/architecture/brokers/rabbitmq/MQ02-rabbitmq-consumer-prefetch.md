---
id: MQ02
title: RabbitMQ Consumer Prefetch
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [rabbitmq]
tier: production
maturity: theory-only
evidence: []
related: [MQ01, MQ03, A55]
---
# RabbitMQ Consumer Prefetch

## Scope

Bound the number of unacknowledged deliveries held by a
consumer.
Size the window from handler concurrency, message size,
processing time and the downstream resource allowance.

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

### Related mechanisms

- [MQ01 · RabbitMQ Publisher Confirms](MQ01-rabbitmq-publisher-confirms.md)
- [MQ03 · RabbitMQ Dead-Letter Routing](MQ03-rabbitmq-dead-letter-routing.md)
- [A55 · Bulkhead Isolation](../../A55-bulkhead-isolation.md)

## Normative Rules

- Enable manual acknowledgements for work requiring durable
  completion.
- Set a finite prefetch before subscribing.
- Limit active handlers separately.
- Include decoded payloads and client buffering in the memory
  estimate.

## Boundary Constraints

RabbitMQ applies a non-global prefetch setting separately to
each consumer.
A value of zero removes this limit.
Sharing a channel does not imply that consumers share one
non-global allowance.
Automatic acknowledgement removes the outstanding-delivery
protection.

## Example

```text
basic.qos(prefetch_count=16, global=false)
basic.consume(queue=jobs, no_ack=false)
consumers per process = 4
upper bound from this setting = 64 unacknowledged deliveries
active handlers per process = 8
```

These are protocol settings and example limits.
With a 256 KiB payload, 64 messages represent 16 MiB of raw
bodies before deserialization.
Eight workers may leave most deliveries waiting locally.
Account for their wait in the acknowledgement timeout.

### Diagnostics

Compare ready and unacknowledged queue counts while slowing the
database.
Inspect handler start delay and resident memory.
A low ready count can hide a long private backlog.
Observe whether other consumers receive a fair share.

### Operational response

Reduce prefetch or worker demand before increasing database
connections.
Stop new deliveries during drain and finish or requeue
outstanding work.
With concurrent completion acknowledge individual delivery tags
on their original channel unless a complete prefix is known.

## Trade-offs

Small windows can leave workers waiting on network latency.
Large windows increase recovery bursts after disconnects and
can concentrate work on a slow consumer.

## Verification Signals

- Measure throughput, p99 delivery-to-start time, resident
  memory and redelivery volume after terminating one process.
- Confirm in-flight count follows the active subscription
  count.
- Check downstream saturation independently.

### Reference

[RabbitMQ Consumer Prefetch — technical documentation](https://www.rabbitmq.com/docs/consumer-prefetch)

## Anti-Patterns

- Using a prefetch of zero to disable consumption.
- Acknowledging every tag below a completed delivery while
  earlier jobs are still active.
