---
id: MY03
title: InnoDB Purge Lag and Undo History
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [MY01, MY02, PG04]
---
# InnoDB Purge Lag and Undo History

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Investigate rising undo history, storage pressure or slow
secondary index scans after sustained updates.
Identify whether old read views or insufficient purge
throughput prevent cleanup.

### Related mechanisms

- [MY01 · MySQL Composite Secondary Indexes](MY01-mysql-composite-secondary-indexes.md)
- [MY02 · InnoDB Locking Reads with FOR UPDATE](MY02-innodb-locking-reads-with-for-update.md)
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](../postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)

## Normative Rules

- Sample history list length over time alongside
  committed writes.
- Inventory long transactions and consistent snapshots.
- Measure storage latency and active purge work before
  changing server settings.
- Record effective values for the deployed version.

## Boundary Constraints

InnoDB retains prior versions while an active read view
can require them.
Background purge removes obsolete history and
delete-marked entries when safe.
History list length is neither a byte counter nor a count
of affected application rows.

## Example

```sql
SHOW ENGINE INNODB STATUS;
SELECT trx_id, trx_started, trx_state, trx_rows_modified
FROM information_schema.innodb_trx
ORDER BY trx_started;
SHOW VARIABLES LIKE 'innodb_purge%';
```

Inspect the TRANSACTIONS section and correlate the oldest
transactions with the reporting and export schedules.
A read-only transaction can pin history with very few
modified rows.
Avoid copying raw statement text into general logs.

### Diagnostics

Hold a consistent snapshot on an isolated instance.
Update a bounded set of rows from another session.
Observe undo history before and after the reader
finishes.
Compare the slope with the write rate held constant.

### Operational response

Close abandoned transactions through their owners.
Split long exports into smaller snapshots only if their
consistency contract permits it.
If history still grows after readers finish, throttle
maintenance writes and investigate purge I/O capacity.

## Trade-offs

More purge concurrency can compete with user traffic.
Smaller write batches reduce individual transaction size
but do not release another session's old snapshot.
Space reuse may precede file shrinkage.

## Verification Signals

- Record history growth, time to drain, undo space and
  foreground p99 latency.
- Check recovery through another peak.
- Distinguish a short spike from sustained failure to
  catch up.

### Reference

[InnoDB Purge Lag and Undo History — technical documentation](https://dev.mysql.com/doc/refman/8.4/en/innodb-purge-configuration.html)

## Anti-Patterns

- Increasing purge threads while a snapshot blocks
  removal.
- Running a table rebuild as the first response to rising
  history.
