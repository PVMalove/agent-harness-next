---
id: A11
title: Concurrency Control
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
  - A21
---
# Concurrency Control

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](databases/sql/DB01-mysql-innodb-deadlocks-and-transaction-replay.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)
- [A21 · PostgreSQL as a System of Record](A21-data-store-postgresql.md)

Two writers can change the same row.

- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](databases/sql/DB01-mysql-innodb-deadlocks-and-transaction-replay.md)

- [PG07 · PostgreSQL SELECT FOR UPDATE](databases/sql/postgresql/PG07-postgresql-select-for-update.md)
- [PG09 · PostgreSQL Serializable Transactions](databases/sql/postgresql/PG09-postgresql-serializable-transactions.md)
- [MY02 · InnoDB Locking Reads with FOR UPDATE](databases/sql/mysql/MY02-innodb-locking-reads-with-for-update.md)
- [MS04 · SQL Server UPDLOCK and READPAST Queue Claims](databases/sql/sql-server/MS04-sql-server-updlock-and-readpast-queue-claims.md)
- [SL02 · SQLite BEGIN IMMEDIATE and Busy Handling](databases/sql/sqlite/SL02-sqlite-begin-immediate-and-busy-handling.md)

## Normative Rules

1. Write the invariant and enumerate competing actors.
2. Use row versions for conflicting edits, a unique constraint for
   duplicate creation and a short lock when a decision spans several
   related reads.

## Boundary Constraints

Use a deterministic lock order for a batch.
A queue can skip another worker's locked item.
A balance check cannot treat that locked item as missing.
Use transaction advisory locks only when all writers participate.

## Example

```sql
UPDATE orders SET state = 'paid', version = version + 1
WHERE id = :id AND state = 'pending' AND version = :expected
RETURNING version;
```

### Overlapping updates

#### Arrange

Pause two writers immediately after reading the same revision.
Release them together and capture affected row counts.

#### Exercise the boundary

Let the losing writer reload current state.
Reevaluate whether the requested transition remains legal before retry.

#### Inspect the outcome

Compare the final version with the accepted transition count.
A second success with the original predicate indicates a lost update.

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

### A21 · PostgreSQL as a System of Record

Choose indexes from the equality prefix, sort order and continuation
predicate of the real query.
Compare estimated and actual rows on representative data.
Budget the sum of all host connection pools.

Connect with runtime credentials and prove that schema mutation fails.
Test the critical uniqueness or conservation rule with concurrent
sessions.

## Trade-offs

Optimistic checks avoid waits but amplify retries on hot rows.

## Verification Signals

Interleave two transactions at the read boundary.
Verify the loser can distinguish an absent row from a stale revision and
cannot retry with stale inputs.

## Anti-Patterns

Using a prior SELECT as proof that a later write is safe.
