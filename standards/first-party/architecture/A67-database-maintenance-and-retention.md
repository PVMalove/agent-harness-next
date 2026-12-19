---
id: A67
title: Database Maintenance and Retention
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - postgresql
tier: production
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A21
---
# Database Maintenance and Retention

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A21 · PostgreSQL as a System of Record](A21-data-store-postgresql.md)
- [MS03 · SQL Server Index Maintenance Decisions](databases/sql/sql-server/MS03-sql-server-index-maintenance-decisions.md)
- [MY03 · InnoDB Purge Lag and Undo History](databases/sql/mysql/MY03-innodb-purge-lag-and-undo-history.md)
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](databases/sql/postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)
- [PG05 · PostgreSQL Autovacuum Thresholds](databases/sql/postgresql/PG05-postgresql-autovacuum-thresholds.md)
- [PG06 · PostgreSQL ANALYZE and Column Statistics](databases/sql/postgresql/PG06-postgresql-analyze-and-column-statistics.md)
- [SL03 · SQLite VACUUM and File Compaction](databases/sql/sqlite/SL03-sqlite-vacuum-and-file-compaction.md)

High churn creates dead tuples and large delivery tables.

## Normative Rules

1. Set retention by data role.
2. Preserve inbox keys through the maximum replay window, outbox
   rows until confirmed, and leases until no active owner can use
   them.

## Boundary Constraints

Track transaction age, dead tuples, index growth and vacuum
progress.
Tune fillfactor only for a measured update pattern.
Delete eligible rows in short ordered batches using an indexed
predicate and skip locked rows.

## Example

```sql
DELETE FROM outbox WHERE id IN (
  SELECT id FROM outbox WHERE state = 'sent' AND sent_at < :cutoff
  ORDER BY sent_at, id LIMIT 500 FOR UPDATE SKIP LOCKED
);
```

### Retention during backlog

#### Arrange

Seed an old pending delivery, a leased delivery and completed
records immediately around the cutoff.
Hold a competing claim open.

#### Exercise the boundary

Run one bounded pruning batch and interrupt the next.
Measure lock waits, deleted rows and replication delay.

#### Inspect the outcome

Resume safely from eligible rows.
Pending work and deduplication evidence inside the replay horizon
must survive every batch.

### S57 · C# — Outbox Retention and PostgreSQL Tuning

Filter retention by terminal state and completion time.
Delete bounded batches through an indexed predicate.
Monitor dead tuples, vacuum progress and replica lag before raising
cleanup throughput.

### A21 · PostgreSQL as a System of Record

Choose indexes from the equality prefix, sort order and continuation
predicate of the real query.
Compare estimated and actual rows on representative data.
Budget the sum of all host connection pools.

Connect with runtime credentials and prove that schema mutation
fails.
Test the critical uniqueness or conservation rule with concurrent
sessions.

## Trade-offs

Lower fillfactor reserves space for HOT updates but increases table
size.

## Verification Signals

Run pruning beside delivery and replay.
Compare deleted IDs against the eligibility predicate.
Sample lock duration and verify vacuum can progress after each
batch.

[Catalog evidence, A67](https://github.com/PVMalove/agent-harness-next/issues/834)
Measure outbox pruning batch size and verify pending deliveries survive cleanup.

## Anti-Patterns

Deleting all inbox rows nightly regardless of replay retention.
