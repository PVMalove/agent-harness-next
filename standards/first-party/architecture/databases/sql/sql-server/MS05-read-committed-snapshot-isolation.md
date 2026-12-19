---
id: MS05
title: SQL Server Read Committed Snapshot Isolation
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related: [DB03, MS04]
---
# SQL Server Read Committed Snapshot Isolation

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Evaluate row versioning for readers
blocked by concurrent SQL Server
updates.

### Related mechanisms

- [DB03 · SQL Server Query Store and Plan Regression](../DB03-sql-server-query-store-and-plan-regression.md)
- [MS04 · SQL Server UPDLOCK and READPAST Queue Claims](MS04-sql-server-updlock-and-readpast-queue-claims.md)

## Normative Rules

- Inspect the database option and
  session isolation.
- Inventory queue readers using
  READPAST.
- Measure version storage before a
  controlled rollout.

## Boundary Constraints

At READ COMMITTED with RCSI each
statement gets its own committed view.

Two statements in one transaction can
see different commits.

Writers can still block writers.

## Example

```sql
SELECT name, is_read_committed_snapshot_on
FROM sys.databases WHERE database_id = DB_ID();
```

Hold an uncommitted price update on
connection A.

Read on B under RCSI and observe the
previous price.

Commit A and repeat the read on B.

### Decision table

| Observation | Action |
| --- | --- |
| Each query needs fresh data | Evaluate RCSI |
| Several reads require one view | Evaluate transaction snapshot isolation |

### Operational response

Locate long readers retaining
versions.

Check the version store appropriate to
the database recovery configuration
before expanding traffic.

## Trade-offs

Fewer shared read locks reduce
contention but version maintenance
costs space and write work.

## Verification Signals

Record both values and waits.

Exercise queue claims independently
with the actual locking hints.

### Technical reference

[SQL Server Read Committed Snapshot Isolation — learn.microsoft.com](https://learn.microsoft.com/en-us/sql/relational-databases/sql-server-transaction-locking-and-row-versioning-guide)

## Anti-Patterns

Relying on a statement snapshot for a
multi-statement invariant.
