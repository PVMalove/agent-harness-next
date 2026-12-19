---
id: MQ03
title: RabbitMQ Dead-Letter Routing
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [rabbitmq]
tier: production
maturity: theory-only
evidence: []
related: [BR01, MQ01, A12]
---
# RabbitMQ Dead-Letter Routing

## Scope

[N05 · Database and Infrastructure Operations](../../navigation/N05-reading-map.md)

Route terminal deliveries to an inspectable recovery queue.
Define which failures are permanent, which can retry and who
can authorize replay into the original exchange.

### Related mechanisms

- [BR01 · RabbitMQ Quorum Queues and Majority Loss](../BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [MQ01 · RabbitMQ Publisher Confirms](MQ01-rabbitmq-publisher-confirms.md)
- [A12 · Messaging and Workflow](../../A12-messaging-and-workflow.md)

## Normative Rules

- Declare the destination exchange, queue and binding before
  applying a policy.
- Restrict the policy to the intended source queues.
- Preserve the business message ID and classify failure causes.
- Monitor the recovery destination independently.

## Boundary Constraints

A dead-letter exchange routes publications through bindings.
It does not retain messages by itself.
Missing targets and cycles can lose deliveries.
The default transfer mode does not guarantee safe delivery
through every destination outage.

## Example

```text
exchange = jobs.dead
binding = jobs.dead / terminal -> jobs.review
policy pattern = ^jobs[.]work$
definition = {"dead-letter-exchange":"jobs.dead",
              "dead-letter-routing-key":"terminal"}
consumer rejects permanent delivery with requeue=false
```

Apply the policy to queues in the matching virtual host.
Verify that the declaring principal has the required source and
destination permissions.
Keep the recovery queue outside the source pattern.
Review explicit queue arguments that override the policy.

### Diagnostics

Reject a test record and inspect x-death for source, reason and
count.
Repeat with an expired delivery.
Verify the destination using actual queue contents.
Test target unavailability on isolated data before promising
reliable transfer.

### Operational response

For supported quorum sources evaluate at-least-once
dead-lettering and its overflow and version prerequisites.
Otherwise retain a durable recovery record when loss is
unacceptable.
Repair the cause and replay at a bounded rate with original
IDs.

## Trade-offs

Automatic routing simplifies rejection paths but can hide
destination failures.
Stronger transfer guarantees can retain more data on the
source.
Recovery queues need deliberate retention and access controls.

## Verification Signals

- Track terminal rate by reason, oldest pending review age and
  replay outcomes.
- Confirm there is no route back to the source without explicit
  intervention.
- Test duplicate replay against the consumer inbox.

### Reference

[RabbitMQ Dead-Letter Routing — technical documentation](https://www.rabbitmq.com/docs/dlx)

## Anti-Patterns

- Pointing a dead-letter exchange at an unbound routing key.
- Blindly requeueing a poison message or replaying the entire
  recovery queue at full speed.
