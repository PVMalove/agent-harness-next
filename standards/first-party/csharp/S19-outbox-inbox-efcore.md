---
id: S19
title: C# — EF Core Outbox and Inbox
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S19.cs.txt
    kind: code
implements:
  - A10
related:
  - C06
---
# C# — EF Core Outbox and Inbox

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [S06 · Unit of Work with EF Core](S06-unit-of-work-efcore.md)
- [S47 · Kafka Delivery with Confluent.Kafka](S47-kafka-dotnet-client.md)
- [S57 · Outbox Retention and PostgreSQL Tuning](S57-outbox-retention-and-pg-tuning-dotnet.md)
- [A10 · Outbox, Inbox and Idempotency](../architecture/A10-outbox-inbox-idempotency.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

An EF Core relay publishes staged records.

## Implementation Rules

1. In the business transaction, persist the consumed event ID under a
   unique consumer key, the domain change and new outbox records.
   Acknowledge the input only after commit.
2. In Host.OutboxWorker, create a fresh lease ID per batch. Use
   TimeProvider for the claim time. Choose lease duration from batch
   size, publish timeout and completion margin.
3. Claim eligible rows in a short transaction using
   ILeasedOutbox.ClaimAsync. Release database locks before sending. A
   PostgreSQL adapter may select independent rows with FOR UPDATE SKIP
   LOCKED.
4. Publish sequentially within the lease. Record confirmed delivery with
   a publication time. Record a retryable failure with a next-attempt
   time and no publication time. Both are processed outcomes.
5. Use CompleteAsync(leaseId, processed, token) to persist only the
   processed prefix. If interrupted, use a separate bounded cancellation
   source for the partial flush. Preserve the original interruption if
   that flush fails.
6. Match the lease ID in the update. Unprocessed rows become eligible
   after lease expiry. A lost completion can cause redelivery, so use
   the original event ID and an idempotent inbox.

## Good Example

For rows A, B and C, suppose A was confirmed, B received a retry outcome
and C was interrupted.
Complete the prefix containing A and B.
Keep B pending until its scheduled time.
Do not mark C as published.

[Claim and complete a leased batch](references/S19.cs.txt)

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

## Anti-Pattern

Marking an entire lease successful after only the first publish.

## Verification

Cancel publishing during C.
Assert that the persisted outcomes for A and B differ and C remains
recoverable.
Let another worker reclaim C, then deliver an old completion.
Assert the stale lease updates zero rows.
Crash after broker acceptance but before the completion write.
Deliver the same event twice and count one committed consumer effect.
