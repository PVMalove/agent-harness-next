---
id: MY04
title: InnoDB Gap and Next-Key Locks
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [DB01, MY02]
---
# InnoDB Gap and Next-Key Locks

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Explain an insert blocked by a range
reader in an InnoDB transaction at
REPEATABLE READ.

### Related mechanisms

- [DB01 · MySQL InnoDB Deadlocks and Transaction Replay](../DB01-mysql-innodb-deadlocks-and-transaction-replay.md)
- [MY02 · InnoDB Locking Reads with FOR UPDATE](MY02-innodb-locking-reads-with-for-update.md)

## Normative Rules

- Identify the selected index and
  isolation level.
- Reproduce with known neighboring keys.
- Keep the locking transaction short.

## Boundary Constraints

A next-key lock covers a record and its
preceding gap.

An exact match on an existing unique key
can avoid the gap component.

## Example

```sql
START TRANSACTION;
SELECT id FROM jobs WHERE id BETWEEN 10 AND 20 FOR UPDATE;
```

Seed primary keys 10 and 20.

While the reader holds its locks, insert
15 on a second connection.

Inspect the waiting index and blocking
transaction before releasing either
session.

### Decision table

| Observation | Action |
| --- | --- |
| Point hit on a unique key | Check the record lock |
| Insert waits beside a scanned row | Inspect the gap and scan direction |

### Operational response

Join data_lock_waits with data_locks in
performance_schema.

Roll back the fixture transactions.

Narrow the predicate if the invariant
permits it.

## Trade-offs

READ COMMITTED reduces search gap locking
but changes repeat-read semantics.

Foreign key and duplicate checks can still
lock gaps.

## Verification Signals

Compare a point lookup with the range
scan.

Record which inserts wait under each plan.

### Technical reference

[InnoDB Gap and Next-Key Locks — dev.mysql.com](https://dev.mysql.com/doc/refman/8.4/en/innodb-locking.html)

## Anti-Patterns

Inferring the locked interval from the
number of returned rows.
