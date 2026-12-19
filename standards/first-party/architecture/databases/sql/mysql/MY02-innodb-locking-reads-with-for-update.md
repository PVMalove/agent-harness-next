---
id: MY02
title: InnoDB Locking Reads with FOR UPDATE
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [MY01, DB01, PG07]
---
# InnoDB Locking Reads with FOR UPDATE

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Serialize a read followed by dependent writes when one
conditional statement cannot express the full rule.
Identify the selected index and transaction isolation before
predicting lock scope.

### Related mechanisms

- [MY01 · MySQL Composite Secondary Indexes](MY01-mysql-composite-secondary-indexes.md)
- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](../DB01-mysql-innodb-deadlocks-and-transaction-replay.md)
- [PG07 · PostgreSQL SELECT FOR UPDATE](../postgresql/PG07-postgresql-select-for-update.md)

## Normative Rules

- Use an explicit transaction on one connection.
- Select the narrowest key that identifies the protected row.
- Acquire multiple rows in the same order across all writers.
- Commit only after validating the affected counts.

## Boundary Constraints

An exact match on an existing unique key can take a record
lock.
Range scans at REPEATABLE READ can take next-key locks that
also affect inserts.
The scanned access path matters even when the final result is
small.

## Example

```sql
START TRANSACTION;
SELECT available FROM stock
WHERE tenant_id = 7 AND sku = 42 FOR UPDATE;
UPDATE stock SET available = available - 1
WHERE tenant_id = 7 AND sku = 42 AND available > 0;
SELECT ROW_COUNT();
COMMIT;
```

Use a unique key on tenant_id and sku.
The successful path expects one changed row.
Roll back and return the business rejection if the row is
missing or stock is exhausted.
Read ROW_COUNT immediately after the update.

### Diagnostics

Hold the transaction in one test connection.
In another connection try the same key with NOWAIT and then
an adjacent insert under a range scan.
Inspect performance_schema.data_locks and data_lock_waits to
identify the blocked index.

### Operational response

On error explicitly discard the incomplete unit.
Retry a deadlock victim from the transaction boundary using a
bounded policy.
Reconcile a lost commit response separately.
Do not keep a transaction open while returning a connection
to its pool.

| Condition | Choice |
| --- | --- |
| Existing unique key | Record lock |
| Gap before a record | Gap lock |
| Record plus preceding gap | Next-key lock |

## Trade-offs

A narrower predicate reduces contention.
A stronger isolation level can affect gaps and concurrency.
SKIP LOCKED can distribute independent jobs but can hide a
required stock row.

## Verification Signals

- Check concurrent reservations for the final unit.
- Compare locking behavior using a unique lookup and a
  nonunique range.
- Verify the final committed balance through another
  connection.

### Reference

[InnoDB Locking Reads with FOR UPDATE — technical documentation](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking-reads.html)

## Anti-Patterns

- Reading with autocommit and assuming the lock survives
  until a later write.
- Treating skipped rows as proof of absence.
