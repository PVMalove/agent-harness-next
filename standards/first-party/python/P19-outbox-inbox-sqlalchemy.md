---
id: P19
title: Python — SQLAlchemy Outbox and Inbox
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P19.py.txt
    kind: code
implements:
  - A10
related:
  - C06
---
# Python — SQLAlchemy Outbox and Inbox

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [P06 · Unit of Work with SQLAlchemy](P06-unit-of-work-sqlalchemy.md)
- [P10 · Messaging with aio-pika](P10-messaging-aio-pika.md)
- [P29 · Outbox Trace Context](P29-outbox-trace-context-python.md)
- [A10 · Outbox, Inbox and Idempotency](../architecture/A10-outbox-inbox-idempotency.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A SQLAlchemy consumer handles a delivered event.

## Implementation Rules

1. Store an inbox key with a unique consumer and event ID constraint.
2. Insert it in the transaction that applies the local effect and stages
   new events.
3. Use a short lease transaction for the relay.
4. Measure claim, publish and completion separately.
5. Save confirmed and retry outcomes with the current lease token.

## Good Example

On interruption flush the processed prefix under a bounded deadline.
A lost flush can lead to another delivery.
Preserve identity across retries and schedule the next attempt with the
configured backoff.
Do not hold an AsyncSession open during broker IO.

[View Python example for P19](references/P19.py.txt)

### Lost delivery acknowledgement

#### Arrange

Use a stable message ID across attempts and persist the consumer key
alongside the business effect.

#### Exercise the boundary

Drop the connection after commit but before acknowledgement.
Deliver the same envelope to another instance.

#### Inspect the outcome

Compare the consumer key, business row and outgoing records.
Only transport attempts increase on replay.

### A10 · Outbox, Inbox and Idempotency

A relay claims committed records with a lease.
On a partial interruption it completes only the processed prefix.
For a consumer, a unique key over consumer and event ID guards the same
transaction as the business effect.

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

### Review against A10

Choose the producer event ID, consumer identity and replay window.
Store the serialized event, trace carrier and business change in the
same transaction.

At-least-once delivery costs inbox space.
Retain keys for the full replay window.

### Regression check

Deliver one ID concurrently and crash between commit and
acknowledgement.
Verify one change and one outgoing intent.

## Anti-Pattern

Checking for an existing ID in a separate transaction before inserting
the effect.

## Verification

Run concurrent duplicate deliveries, then cancel the relay after the
first confirmation.
Inspect inbox count, outgoing rows, lease ownership and next-attempt
timestamps.
A stale lease must not complete a new owner's row.
