---
id: JS01
title: JetStream Publish Deduplication
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [nats-jetstream]
tier: production
maturity: theory-only
evidence: []
related: [BR03, MQ01]
---
# JetStream Publish Deduplication

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Retry a JetStream publication after the
producer loses its acknowledgement.

### Related mechanisms

- [BR03 · NATS JetStream Pull Consumers and Redelivery](../BR03-nats-jetstream-pull-consumers-and-redelivery.md)
- [MQ01 · RabbitMQ Publisher Confirms](../rabbitmq/MQ01-rabbitmq-publisher-confirms.md)

## Normative Rules

- Derive Nats-Msg-Id from the immutable
  event identity.
- Reuse the same ID and payload on
  retries.
- Compare the duplicate window with
  outage duration.

## Boundary Constraints

The stream remembers IDs for a bounded
interval.

Payload equality is not the deduplication
key.

Consumer redelivery remains possible.

## Example

```text
subject: orders.created
Nats-Msg-Id: order-42-created-v1
payload: {"order":42,"version":1}
```

Publish through a JetStream client and
suppress the first reply in a fixture.

Repeat within the configured window and
compare the returned sequence and
duplicate flag.

### Decision table

| Observation | Action |
| --- | --- |
| Retry inside the window | Reuse the original message ID |
| Window expired | Expect possible delivery of another copy |

### Operational response

Inspect stream configuration and
acknowledgement latency.

When retries exceed the window preserve
the event ID for durable consumer
deduplication.

## Trade-offs

A longer window increases server tracking
cost but absorbs longer publisher
outages.

## Verification Signals

Retry inside and outside the window.

Confirm the business effect stays unique
even when the stream accepts another
copy.

### Technical reference

[JetStream Publish Deduplication — docs.nats.io](https://docs.nats.io/learn/jetstream/publishing)

## Anti-Patterns

Generating a fresh random message ID for
each transport attempt.
