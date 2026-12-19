---
id: PG03
title: PostgreSQL Concurrent Index Creation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG01, PG04, A27]
---
# PostgreSQL Concurrent Index Creation

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Build an index on a live table while ordinary writes
continue.
Plan the extra scans, waits for older transactions and
recovery of a failed build before scheduling the migration.

### Related mechanisms

- [PG01 · PostgreSQL Multicolumn B-Tree Indexes](PG01-postgresql-multicolumn-b-tree-indexes.md)
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](PG04-postgresql-vacuum-and-dead-tuple-reuse.md)
- [A27 · Schema Migrations](../../../A27-schema-migrations.md)

## Normative Rules

- Run CREATE INDEX CONCURRENTLY outside a transaction
  block.
- Serialize concurrent builds on the same table.
- Reserve disk and replication headroom.
- Give the migration a separate step that can detect an
  incomplete earlier attempt.

## Boundary Constraints

The operation still takes locks and can wait for
transactions and old snapshots.
It performs more work than a regular build.
A concurrent build directly on a partitioned parent has
restrictions.
Plan leaf builds separately.

## Example

```sql
CREATE INDEX CONCURRENTLY orders_customer_idx
ON public.orders (customer_id, created_at);
SELECT i.indisready, i.indisvalid, pg_get_indexdef(i.indexrelid)
FROM pg_index i
WHERE i.indexrelid = to_regclass('public.orders_customer_idx');
```

Run the statements separately with autocommit.
Verify the full definition, including predicate and sort
order.
A matching name or a successful IF NOT EXISTS command
cannot prove validity.

### Diagnostics

Inspect pg_stat_progress_create_index for phase, blocks and
lockers.
Compare write latency and replica lag with their pre-build
levels.
For a wait identify the blocking session and its
transaction age before intervening.

### Operational response

After interruption inspect the catalog.
A failed build can leave an invalid index that still
consumes update work.
Review dependencies before dropping the invalid standalone
index concurrently and retrying.
Check duplicate data before retrying a unique build.

## Trade-offs

A regular build may finish sooner during an approved write
outage.
Concurrent creation trades that outage for extra I/O and
more operational states.

## Verification Signals

- Exercise cancellation in staging and rerun the migration.
- Confirm one valid definition, a suitable query plan and
  stable write latency.
- Verify that the migration runner did not wrap the command
  in BEGIN.

### Reference

[PostgreSQL Concurrent Index Creation — technical documentation](https://www.postgresql.org/docs/current/sql-createindex.html)

## Anti-Patterns

- Marking a migration complete from the index name alone.
- Starting parallel builds on a saturated primary.
