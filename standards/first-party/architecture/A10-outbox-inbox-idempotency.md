---
id: A10
title: Outbox, Inbox and Idempotency
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A09
---
# Outbox, Inbox and Idempotency

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [BR01 · RabbitMQ Quorum Queues and Majority Loss](brokers/BR01-rabbitmq-quorum-queues-and-majority-loss.md)
- [BR02 · Kafka Replay and External Side Effects](brokers/BR02-kafka-replay-and-external-side-effects.md)
- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)
- [A09 · Unit of Work](A09-unit-of-work.md)

A committed change must reach another process despite crashes.

- [SD05 · Idempotent Commands and Ambiguous Commit Results](system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](databases/sql/postgresql/PG08-postgresql-skip-locked-batch-claims.md)
- [MS04 · SQL Server UPDLOCK and READPAST Queue Claims](databases/sql/sql-server/MS04-sql-server-updlock-and-readpast-queue-claims.md)

## Normative Rules

1. Choose the producer event ID, consumer identity and replay window.
2. Store the serialized event, trace carrier and business change in the
   same transaction.

## Boundary Constraints

A relay claims committed records with a lease.
On a partial interruption it completes only the processed prefix.
For a consumer, a unique key over consumer and event ID guards the same
transaction as the business effect.

## Example

```sql
WITH target AS (
  SELECT id FROM accounts WHERE id = :account FOR UPDATE
), accepted AS (
  INSERT INTO inbox(consumer, event_id) SELECT 'billing', :id FROM target
  ON CONFLICT (consumer, event_id) DO NOTHING RETURNING 1
)
UPDATE accounts SET balance = balance - :amount
WHERE id = :account AND EXISTS (SELECT 1 FROM accepted);
```

If no row changes, distinguish a duplicate from a missing account before
acknowledging the delivery.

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

### S10 · C# — RabbitMQ Messaging

Declare exchanges, bindings and queue arguments consistently across
producers and consumers.
Await publisher confirms and handle unroutable messages.
Acknowledge a delivery only after the local transaction commits.

### P10 · Python — Messaging with aio-pika

Declare durable exchanges, queues and bindings during resource
initialization.
Use a confirmed channel with mandatory returns, persistent delivery and
a stable message ID.
Bound prefetch per consumer.
Commit the inbox effect before ACK.
On retry confirm the replacement publication before acknowledging the
original.

## Trade-offs

At-least-once delivery costs inbox space.
Retain keys for the full replay window.

## Verification Signals

Test a producer crash before commit, a relay crash after broker
acceptance and a consumer crash before ACK.
Count committed effects separately from delivery attempts.

## Anti-Patterns

Sending the event before the database commits.
