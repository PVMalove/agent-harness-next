---
id: MS04
title: SQL Server UPDLOCK and READPAST Queue Claims
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related: [MS02, PG08, A10]
---
# SQL Server UPDLOCK and READPAST Queue Claims

## Scope

Claim eligible jobs from a SQL Server queue without making
every worker wait behind the first locked row.
Define the supported isolation and database settings
explicitly.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [MS02 · SQL Server Filtered Indexes](MS02-sql-server-filtered-indexes.md)
- [PG08 · PostgreSQL SKIP LOCKED Batch Claims](../postgresql/PG08-postgresql-skip-locked-batch-claims.md)
- [A10 · Outbox, Inbox and Idempotency](../../../A10-outbox-inbox-idempotency.md)

## Normative Rules

- Use an updateable ordered CTE and one UPDATE with OUTPUT.
- Keep the claim transaction short.
- Record a unique lease token and expiry.
- Check READ_COMMITTED_SNAPSHOT before choosing hints and
  test the actual worker session isolation.

## Boundary Constraints

The example assumes locking READ COMMITTED with
READ_COMMITTED_SNAPSHOT off.
READPAST skips row locks but can still wait on page locks.
ROWLOCK is not an absolute guarantee against escalation.
Reevaluate READCOMMITTEDLOCK requirements under row
versioning.

## Example

```sql
;WITH picked AS (
  SELECT TOP (10) * FROM dbo.Jobs WITH (UPDLOCK, READPAST, ROWLOCK)
  WHERE State = 'ready' AND DueAt <= SYSUTCDATETIME()
  ORDER BY DueAt, Id
)
UPDATE picked SET State = 'running', LeaseId = @lease,
  LeaseUntil = DATEADD(second, 60, SYSUTCDATETIME())
OUTPUT inserted.Id, inserted.LeaseId;
```

Bind a new uniqueidentifier for each batch.
Wait for successful commit before dispatching returned rows.
OUTPUT can deliver values even if a statement later rolls
back.
Do not rely on output row order.

### Diagnostics

Hold a claim open in one connection.
Start another worker and compare selected IDs.
Inspect the actual plan and lock waits if the second claim
stalls.
Check for large scans, lock escalation and index
maintenance.

### Operational response

Reclaim expired leases conditionally.
Match job ID, running state and token when marking
completion.
Reject an old worker after reassignment and deduplicate
downstream effects independently of lease ownership.

## Trade-offs

A narrow filtered index reduces scanned work.
A larger batch reduces round trips but holds more locks and
increases the time needed to complete the last job.

## Verification Signals

- Test independent claims, rollback after OUTPUT, lease
  expiry and stale completion.
- Record oldest ready age and blocking time.
- Repeat with the deployed isolation settings.

### Reference

[SQL Server UPDLOCK and READPAST Queue Claims — technical documentation](https://learn.microsoft.com/en-us/sql/t-sql/queries/hints-transact-sql-table)

## Anti-Patterns

- Using NOLOCK to claim jobs.
- Starting external work before the transaction commits or
  assuming READPAST guarantees fairness.
