---
id: P34
title: Python — RabbitMQ Retry Ladder
audience:
  - developer
  - code-review
languages:
  - python
technologies:
  - rabbitmq
tier: production
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P34.py.txt
    kind: code
implements:
  - A45
  - A23
related:
  - C06
---
# Python — RabbitMQ Retry Ladder

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A23 · Reliable Delivery with RabbitMQ](../architecture/A23-message-broker-rabbitmq.md)
- [A45 · Resilience Patterns](../architecture/A45-resilience-patterns.md)
- [P10 · Messaging with aio-pika](P10-messaging-aio-pika.md)
- [BR01 · RabbitMQ Quorum Queues and Majority Loss](../architecture/brokers/BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A RabbitMQ consumer delays transient failures.

## Implementation Rules

1. Declare ordered retry queues with a queue TTL and dead-letter route
   back to work.
2. Read queue names from x-death.
3. Choose the stage after the furthest known retry queue.
4. Ignore other queues and malformed entries.
5. Confirm replacement publication before ACK.
6. At exhaustion reject without requeue only when the final DLQ is
   configured.

## Good Example

The broker can compress x-death entries and present them out of order.
If stage two appears before stage one, the next target is stage three.
Summing counts can skip a stage or send work backwards.

[View Python example for P34](references/P34.py.txt)

### Retry history in reverse order

#### Arrange

Prepare a delivery with delay.30s followed by delay.5s
in x-death.
Give the older queue a large compressed count.
Include an unrelated queue and a malformed element.

#### Exercise the boundary

Call next_stage on the history and its reverse.
Fail the first attempt to publish the selected retry.
Repeat with delay.120s already present in the history.

#### Inspect the outcome

Both orders select delay.120s.
A failed publication leaves the original delivery
recoverable.
The exhausted history selects orders.dlq.
Verify the configured binding before rejecting without
requeue so that terminal messages remain inspectable.

### A45 · Resilience Patterns

Let a broker delay queue own the next
retry instead of sleeping inside an
aio-pika handler. Separate rejected
messages from work whose outcome is
uncertain.

Stop the worker during a delay. Restart
it and verify broker history determines
the next attempt without an in-memory
counter.

### A23 · Reliable Delivery with RabbitMQ

Read x-death entries by queue and reason. A
dead letter from an expiry queue must not
count as an independent handler rejection.
Route terminal failures to a separate queue.

Replay a message with reversed history.
Check the chosen delay and verify that the
last attempt cannot return to the first
rung.

## Anti-Pattern

Calling reject(requeue=True) on every failure and creating a hot loop.

## Verification

Test absent headers, repeated entries, unrelated queues, reversed
history and a failed retry publish.
Inspect the broker to verify expiry returns to work and exhausted
deliveries reach the intended DLQ.
