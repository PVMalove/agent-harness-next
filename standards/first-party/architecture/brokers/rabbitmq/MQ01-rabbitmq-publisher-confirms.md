---
id: MQ01
title: RabbitMQ Publisher Confirms
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [rabbitmq]
tier: production
maturity: theory-only
evidence: []
related: [BR01, MQ02, MQ03]
---
# RabbitMQ Publisher Confirms

## Scope

Use publisher confirms to decide when an outbox relay can
mark a publication accepted by the broker.
Keep routing evidence and consumer completion as separate
facts in the delivery protocol.

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

### Related mechanisms

- [BR01 · RabbitMQ Quorum Queues and Majority Loss](../BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [MQ02 · RabbitMQ Consumer Prefetch](MQ02-rabbitmq-consumer-prefetch.md)
- [MQ03 · RabbitMQ Dead-Letter Routing](MQ03-rabbitmq-dead-letter-routing.md)

## Normative Rules

- Enable confirms before publishing.
- Correlate channel sequence numbers with durable outbox IDs.
- Bound the outstanding window by both messages and bytes.
- Register returned-message handling before sending mandatory
  publications.

## Boundary Constraints

A positive confirmation does not prove that a consumer
processed the message.
An unroutable mandatory message can return before the
corresponding confirmation.
Channel sequence numbers restart with a new channel and
cannot identify a business operation.

## Example

```text
channel generation = 4
confirm.select -> confirm.select-ok
publish mandatory, sequence 18, message ID M
basic.return for M -> mark routing failure
basic.ack tag 18 -> resolve attempt without marking M delivered
```

Track the channel generation and routing state together.
An acknowledgement with multiple set covers outstanding
sequence numbers through the tag.
Resolve each entry according to its own return state.
Keep the message ID when creating a replacement publication.

### Diagnostics

Remove the intended binding in an isolated exchange and
observe return and confirmation callbacks.
Interrupt the connection after sending a batch.
Compare broker queue counts with pending outbox rows and
unresolved callback entries.

### Operational response

On channel loss stop admitting new publications to that
channel.
Treat outstanding attempts as unknown.
Recreate confirm tracking, restore routing and retry from
durable records.
Use inbox uniqueness to absorb duplicates after lost
acknowledgements.

## Trade-offs

Synchronous confirmation per message simplifies bookkeeping
but limits throughput.
Larger windows improve utilization and increase memory and
the possible replay set during reconnect.

## Verification Signals

- Measure publish-to-confirm latency, outstanding bytes,
  returns, negative acknowledgements and oldest unsent age.
- Test individual and multiple acknowledgements.
- Verify that a returned message cannot become successful
  through a later callback.

### Reference

[RabbitMQ Publisher Confirms — technical documentation](https://www.rabbitmq.com/docs/confirms)

## Anti-Patterns

- Deleting the outbox row after a socket write.
- Reusing an old channel delivery tag as the durable
  deduplication key.
