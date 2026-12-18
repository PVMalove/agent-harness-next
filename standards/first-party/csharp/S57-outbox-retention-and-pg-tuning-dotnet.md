---
id: S57
title: C# — Outbox Retention and PostgreSQL Tuning
audience:
  - developer
  - code-review
languages:
  - csharp
technologies:
  - postgresql
tier: production
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S57.cs.txt
    kind: code
implements:
  - A67
  - A21
related:
  - C06
---
# C# — Outbox Retention and PostgreSQL Tuning

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A67 · Database Maintenance and Retention](../architecture/A67-database-maintenance-and-retention.md)
- [A21 · PostgreSQL as a System of Record](../architecture/A21-data-store-postgresql.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S05 · EF Core Persistence](S05-efcore-persistence.md)

A PostgreSQL-backed .NET outbox accumulates completed records.

- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](../architecture/databases/sql/postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)
- [PG05 · PostgreSQL Autovacuum Thresholds](../architecture/databases/sql/postgresql/PG05-postgresql-autovacuum-thresholds.md)
- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](../architecture/databases/sql/postgresql/PG08-postgresql-skip-locked-batch-claims.md)

## Implementation Rules

1. Filter retention by terminal state and completion time.
2. Delete bounded batches through an indexed predicate.
3. Monitor dead tuples, vacuum progress and replica lag before raising
   cleanup throughput.

## Good Example

A long outage leaves old unsent entries beside delivered rows.
Age alone cannot distinguish backlog from disposable history.
Keep inbox keys for the full redelivery horizon.

[View C# example for S57](references/S57.cs.txt)

### Retention during backlog

#### Arrange

Seed an old pending delivery, a leased delivery and completed records
immediately around the cutoff.
Hold a competing claim open.

#### Exercise the boundary

Run one bounded pruning batch and interrupt the next.
Measure lock waits, deleted rows and replication delay.

#### Inspect the outcome

Resume safely from eligible rows.
Pending work and deduplication evidence inside the replay horizon must
survive every batch.

### A67 · Database Maintenance and Retention

Track transaction age, dead tuples, index growth and vacuum progress.
Tune fillfactor only for a measured update pattern.
Delete eligible rows in short ordered batches using an indexed predicate
and skip locked rows.

Run pruning beside delivery and replay.
Compare deleted IDs against the eligibility predicate.
Sample lock duration and verify vacuum can progress after each batch.

### A21 · PostgreSQL as a System of Record

Choose indexes from the equality prefix, sort order and continuation
predicate of the real query.
Compare estimated and actual rows on representative data.
Budget the sum of all host connection pools.

Connect with runtime credentials and prove that schema mutation fails.
Test the critical uniqueness or conservation rule with concurrent
sessions.

### Review against A67

Set retention by data role.
Preserve inbox keys through the maximum replay window, outbox rows until
confirmed, and leases until no active owner can use them.

Lower fillfactor reserves space for HOT updates but increases table
size.

## Anti-Pattern

Deleting by creation time alone or treating fillfactor 80 as a universal
default.

## Verification

Seed pending, leased and completed rows around the cutoff.
Interrupt cleanup between batches and verify that restart preserves
every unfinished message.
