---
id: MY05
title: MySQL Online DDL and Metadata Locks
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mysql]
tier: production
maturity: theory-only
evidence: []
related: [DB10, MY04]
---
# MySQL Online DDL and Metadata Locks

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Add an InnoDB secondary index while bounded
foreground writes continue.

### Related mechanisms

- [DB10 · Expand and Contract Migrations](../../DB10-expand-contract-migrations.md)
- [MY04 · InnoDB Gap and Next-Key Locks](MY04-innodb-gap-and-next-key-locks.md)

## Normative Rules

- Check support for the exact operation.
- Request the allowed algorithm and lock
  mode explicitly.
- Limit metadata wait time on the migration
  session.

## Boundary Constraints

LOCK=NONE permits concurrent DML during
supported work.

The server can still require exclusive
metadata access at phase boundaries.

## Example

```sql
SET SESSION lock_wait_timeout = 5;
ALTER TABLE orders ADD INDEX ix_created (created_at),
 ALGORITHM=INPLACE, LOCK=NONE;
```

Hold an old read transaction on a test
table.

Start the alter from a second session.

Measure whether later readers queue behind
the pending metadata change.

### Decision table

| Observation | Action |
| --- | --- |
| DDL waits before building | Find long metadata holders |
| DML stalls near completion | Inspect the lock upgrade queue |

### Operational response

Inspect performance_schema.metadata_locks
and owning threads.

Stop the migration when the wait budget
expires.

Verify the catalog before retrying.

## Trade-offs

Concurrent index creation consumes temporary
space and write bandwidth.

An unsupported explicit algorithm fails
early.

## Verification Signals

Test both a blocked and an uncontended run.

Compare write latency and confirm the
intended index exists once.

### Technical reference

[MySQL Online DDL and Metadata Locks — dev.mysql.com](https://dev.mysql.com/doc/refman/8.4/en/innodb-online-ddl-performance.html)

## Anti-Patterns

Treating online DDL as a guarantee of zero
blocking.
