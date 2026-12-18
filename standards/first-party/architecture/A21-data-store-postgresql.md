---
id: A21
title: PostgreSQL as a System of Record
audience:
  - architect
  - code-review
languages:
  - any
technologies:
  - postgresql
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related:
  - A11
---
# PostgreSQL as a System of Record

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](databases/sql/DB01-mysql-innodb-deadlocks-and-transaction-replay.md)
- [DB03 · SQL Server Query Store and Plan Regression](databases/sql/DB03-sql-server-query-store-and-plan-regression.md)
- [DB04 · SQLite WAL and Single-Writer Capacity](databases/sql/DB04-sqlite-wal-and-single-writer-capacity.md)
- [A11 · Concurrency Control](A11-concurrency-control.md)

A service stores authoritative records in PostgreSQL.

- [DB02 · PostgreSQL Execution Plans under Skew](databases/sql/DB02-postgresql-execution-plans-under-skew.md)

- [PG01 · PostgreSQL Multicolumn B-Tree Indexes](databases/sql/postgresql/PG01-postgresql-multicolumn-b-tree-indexes.md)
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](databases/sql/postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)
- [PG07 · PostgreSQL SELECT FOR UPDATE](databases/sql/postgresql/PG07-postgresql-select-for-update.md)
- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](databases/sql/postgresql/PG08-postgresql-skip-locked-batch-claims.md)
- [PG10 · PostgreSQL Range Partitioning and Pruning](databases/sql/postgresql/PG10-postgresql-range-partitioning-and-pruning.md)

## Normative Rules

1. List the owning service, migration identity and runtime identities
   for each database.
2. Choose isolation per invariant and record how serialization failures
   restart the complete operation.

## Boundary Constraints

Choose indexes from the equality prefix, sort order and continuation
predicate of the real query.
Compare estimated and actual rows on representative data.
Budget the sum of all host connection pools.

## Example

```sql
CREATE INDEX orders_customer_recent
ON orders (customer_id, created_at DESC, id DESC);
```

### Contended claim query

#### Arrange

Seed ready jobs with identical timestamps and a deterministic ID tie
breaker.
Hold the first row lock in session A.

#### Exercise the boundary

Claim a bounded batch in session B and inspect its plan and lock waits.
Commit the claim before leaving the database.

#### Inspect the outcome

Release A and poll again.
Previously skipped work remains eligible and committed claims cannot be
stolen before expiry.

### S17 · C# — PostgreSQL with Npgsql

Reuse a configured NpgsqlDataSource per connection pool.
Dispose commands, readers and connections promptly.
Bind typed parameters and keep all transactional commands on one
connection.

### P17 · Python — PostgreSQL with asyncpg

Build the PostgreSQL async engine once per host using
postgresql+asyncpg.
Budget pool_size and max_overflow across processes.
Configure acquisition and statement timeouts separately.
Use parameterized conditional writes and inspect the returned row.
Acquire transaction advisory locks only inside the owning transaction.

### C08 · Technology Roles Matrix

Identify the write owner and allowed readers.
State durability, ordering, tenant scope, recovery source and behavior
on outage.
Select a supported existing adapter before adding a second library for
the same capability.

## Trade-offs

Stronger isolation can abort transactions.
Retry the whole operation only when safe.

## Verification Signals

Connect with runtime credentials and prove that schema mutation fails.
Test the critical uniqueness or conservation rule with concurrent
sessions.

## Anti-Patterns

Granting every service write access to a shared public schema.
