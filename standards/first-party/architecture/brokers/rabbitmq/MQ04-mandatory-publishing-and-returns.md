---
id: MQ04
title: RabbitMQ Mandatory Publishing and Returns
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [rabbitmq]
tier: production
maturity: theory-only
evidence: []
related: [MQ01, MQ03]
---
# RabbitMQ Mandatory Publishing and Returns

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Detect messages accepted by RabbitMQ that
matched no destination queue.

### Related mechanisms

- [MQ01 · RabbitMQ Publisher Confirms](MQ01-rabbitmq-publisher-confirms.md)
- [MQ03 · RabbitMQ Dead-Letter Routing](MQ03-rabbitmq-dead-letter-routing.md)

## Normative Rules

- Enable publisher confirms.
- Register the return handler before publishing.
- Set mandatory and correlate returns with a
  stable message ID.

## Boundary Constraints

A positive confirm can follow an unroutable
return.

An alternate exchange can route the message
elsewhere.

Neither signal proves a consumer committed its
work.

## Example

```text
exchange: orders
routing key: order.created
mandatory: true
message_id: event-42
```

Publish with a missing binding on an exchange
without an alternate route.

Capture basic.return and the subsequent confirm.

Keep routing failure visible after
acknowledgement.

### Decision table

| Observation | Action |
| --- | --- |
| Return followed by confirm | Keep routing failure visible |
| Connection lost before outcome | Replay with deduplication |

### Operational response

Check exchange type and bindings.

Repair the route before replaying the outbox
row.

Bound retries on permanent configuration errors.

## Trade-offs

Tracking returns adds per-message state but
separates routing failures from connection loss.

## Verification Signals

Add the binding and repeat.

Verify the queue receives the event and a
returned publication never marks the outbox row
delivered.

### Technical reference

[RabbitMQ Mandatory Publishing and Returns — www.rabbitmq.com](https://www.rabbitmq.com/docs/publishers)

## Anti-Patterns

Removing a pending publication on confirm while
ignoring its return.
