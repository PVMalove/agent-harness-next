---
id: BR03
title: NATS JetStream Pull Consumers and Redelivery
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [nats-jetstream]
tier: highload
maturity: theory-only
evidence: []
related:
  - A12
---
# NATS JetStream Pull Consumers and Redelivery

## Scope

[N02 · Technology and Operations Reading Map](../navigation/N02-reading-map.md)

- [A12 · Messaging and Workflow](../A12-messaging-and-workflow.md)
- [BR01 · RabbitMQ Quorum Queues and Majority Loss](BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [JS01 · JetStream Publish Deduplication](nats/JS01-publish-deduplication.md)
- [SD01 · Admission Control and Tenant Fairness](../system-design/SD01-admission-control-and-tenant-fairness.md)

A pool of workers pulls durable jobs from a stream.
Choose a delivery policy that tolerates slow handlers,
process loss and a missing acknowledgement without
unbounded local queues.

## Normative Rules

- The operator must define retention and an explicit
  acknowledgement policy.
- Workers must fetch only work that fits their
  available processing slots.
- The handler must preserve a stable operation
  identity across attempts.
- Bound retry attempts and assign responsibility for
  messages that exhaust them.

## Boundary Constraints

AckWait starts at delivery.
Include time spent waiting inside a fetched batch.
An in-progress acknowledgement resets the timer while
work continues.
It does not commit the external side effect or make
the current worker an exclusive owner.

## Example

```text
worker slots = 4, fetched jobs = 12
each job takes 8 seconds, three waves take 24 seconds
illustrative AckWait = 15 seconds
last wave risks redelivery before completion
```

Fetch up to four jobs when four slots are free.
Refill as jobs finish.
For legitimate longer work send progress only while
the task is active and retain an overall execution
deadline.
Check the configured backoff when it replaces the
normal acknowledgement timeout.

### Failure exercise

Pause one worker after its database commit and before
its acknowledgement.
Let the server redeliver to another worker.
Repeat with the first worker stalled before commit and
allow both to race.

### Recovery and acceptance

Use a unique operation key in the destination
transaction.
The second attempt observes a committed result or
competes through the same constraint.
Record permanent failures before terminating delivery.
Delay retryable failures to avoid immediate redelivery
loops.

## Trade-offs

Longer waits reduce unnecessary duplicates but slow
recovery of abandoned work.
Larger fetches can improve throughput at the cost of
queue time, memory and fairness among workers.

## Verification Signals

- Observe pending acknowledgements, redelivery counts,
  processing time and time spent waiting after fetch.
- Verify the recovery procedure for exhausted
  deliveries.
- Check that draining workers stop requesting new
  batches before termination.

### Technical reference

[NATS JetStream Pull Consumers and Redelivery — source documentation](https://docs.nats.io/learn/jetstream/acknowledgment)

## Anti-Patterns

- Treating a progress acknowledgement as proof of
  success.
- Assuming a consumer delivery limit automatically
  moves failed payloads to a separate recovery stream.
