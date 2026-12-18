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
  - repo: PVMalove/agent-harness-next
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

### Unroutable publication

#### Arrange

Publish a uniquely identified message with mandatory routing to a test
exchange.
Remove its queue binding first.

#### Exercise the boundary

Observe the returned message separately from publisher confirmation.
Keep the source record eligible for repair.

#### Inspect the outcome

Restore the binding and replay with the original identity.
Confirm the intended queue receives the message and the source
completion is recorded.

### A45 · Resilience Patterns

Use capped exponential delay with full jitter.
Honor a retry hint only within the caller's remaining time.
A breaker rejects calls during an outage while a bulkhead limits
concurrent load.
Do not count validation failures as dependency outages.

Simulate a timeout after remote acceptance, a 429, a sustained 503 and
caller cancellation.
Observe the total elapsed time, number of sends and deduplicated
effects.

### A23 · Reliable Delivery with RabbitMQ

A mandatory return means routing failed even if the broker confirms
receipt.
Persist the failure or retry schedule.
At the receiver commit the inbox transaction before ACK and limit
outstanding deliveries with prefetch.

Test a missing binding, a lost confirmation, a poison payload and a
restart with unacknowledged work.
Inspect both the business table and the final dead-letter queue.

## Anti-Pattern

Calling reject(requeue=True) on every failure and creating a hot loop.

## Verification

Test absent headers, repeated entries, unrelated queues, reversed
history and a failed retry publish.
Inspect the broker to verify expiry returns to work and exhausted
deliveries reach the intended DLQ.
