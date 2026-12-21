---
id: DB01
title: MySQL InnoDB Deadlocks and Transaction Replay
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related:
  - A11
---
# MySQL InnoDB Deadlocks and Transaction Replay

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [A11 · Concurrency Control](../../A11-concurrency-control.md)
- [DB02 · PostgreSQL Execution Plans under Skew](DB02-postgresql-execution-plans-under-skew.md)
- [MY01 · MySQL Composite Secondary Indexes](mysql/MY01-mysql-composite-secondary-indexes.md)
- [MY02 · InnoDB Locking Reads with FOR UPDATE](mysql/MY02-innodb-locking-reads-with-for-update.md)
- [MY03 · InnoDB Purge Lag and Undo History](mysql/MY03-innodb-purge-lag-and-undo-history.md)
- [SD05 · Idempotent Commands and Ambiguous Commit Results](../../system-design/SD05-idempotent-commands-and-ambiguous-commit-results.md)

Two multi-row updates touch the same inventory keys
in opposite order.
Use this procedure when InnoDB selects a deadlock
victim under concurrent writes.

## Normative Rules

- The handler must sort the complete set of keys
  before taking locks.
- Every writer must follow the same order, including
  maintenance jobs.
- The schema must index the predicates that locate
  those keys.
- The retry owner must keep the original operation ID
  and bound attempts by the request deadline.

## Boundary Constraints

Distinguish a reported deadlock rollback from a lost
commit response.
After a deadlock, start a fresh transaction and
reload every input.
After a lost response, check the operation ledger
before attempting another debit.
A lock wait timeout requires explicit handling of the
transaction state.
Roll back the unit before retrying.

## Example

```sql
SELECT sku, available FROM stock WHERE sku = 7 FOR UPDATE;
SELECT sku, available FROM stock WHERE sku = 9 FOR UPDATE;
```

Acquire these rows inside one transaction using an
indexed unique SKU.
Include tenant identity in both predicates if SKUs
are tenant-local.
Validate both balances before applying either change.
Commit the ledger and outbox with the balances.

### Failure exercise

Session A holds key 7 and session B holds key 9.
Request the other key from each session on an
isolated fixture.
Capture the victim error and inspect SHOW ENGINE
INNODB STATUS for the participating statements and
indexes.

### Recovery and acceptance

Replay the victim through the normal handler with
randomized delay.
Count committed operations by ID.
Verify that balances reflect each accepted request
once and no notification escaped from the aborted
attempt.

## Trade-offs

Short transactions reduce contention.
Additional indexes can narrow the lock footprint but
increase maintenance on every write.
A hot record can still serialize a large fraction of
the workload.

## Verification Signals

- Measure deadlocks per committed transaction, lock
  time and retry exhaustion at peak concurrency.
- Compare both key orders with the same data
  distribution.
- Investigate a repeated victim before raising retry
  limits.

### Technical reference

[MySQL InnoDB Deadlocks and Transaction Replay — source documentation](https://dev.mysql.com/doc/refman/8.4/en/innodb-deadlocks-handling.html)

## Anti-Patterns

- Retrying only the final UPDATE after the engine
  rolled back earlier changes.
- Calling a payment provider while both inventory
  locks remain held.
