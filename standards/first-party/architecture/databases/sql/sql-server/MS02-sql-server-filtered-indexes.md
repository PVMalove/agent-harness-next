---
id: MS02
title: SQL Server Filtered Indexes
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related: [MS01, MS03, PG02]
---
# SQL Server Filtered Indexes

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Use a filtered nonclustered index for a stable subset
such as unprocessed rows.
Measure subset size and state transition rate before
committing to a separate access path.

### Related mechanisms

- [MS01 · SQL Server Nonclustered Indexes with INCLUDE](MS01-sql-server-nonclustered-indexes-with-include.md)
- [MS03 · SQL Server Index Maintenance Decisions](MS03-sql-server-index-maintenance-decisions.md)
- [PG02 · PostgreSQL Partial Index Predicates](../postgresql/PG02-postgresql-partial-index-predicates.md)

## Normative Rules

- Use a supported simple filter.
- Keep query predicates consistent with the indexed
  subset.
- Check required session SET options for creation and
  data changes.
- Include filter columns needed by the selected query or
  plan.

## Boundary Constraints

A reusable parameterized plan must remain correct for
parameter values outside the filter.
The optimizer may decline a filtered index when it
cannot prove eligibility.
Filtered statistics describe the indexed population.

## Example

```sql
CREATE INDEX IX_Jobs_Pending ON dbo.Jobs (QueueId, DueAt, Id)
INCLUDE (ProcessedAt) WHERE ProcessedAt IS NULL;
SELECT TOP (20) Id FROM dbo.Jobs
WHERE ProcessedAt IS NULL AND QueueId = 7
ORDER BY DueAt, Id;
```

The filtered column is present in the index to support
the IS NULL access pattern.
The queue remains a normal search key.
Completing a job removes the row from the subset.
Check that the update plan maintains the index.

### Diagnostics

Inspect the actual plan from the service connection.
Compare the fixed pending predicate with a broader
administrative query.
Check statistics freshness after a large ingestion burst
and the effect of connection settings.

### Operational response

If rows accumulate faster than processing, reevaluate
the cost once pending work dominates the table.
Compare a full index under backlog conditions.
Restore the prior definition through the migration path
if write latency regresses.

## Trade-offs

A selective filter reduces leaf pages and can improve
estimates.
Heavy transitions still create update cost.
Too many competing filtered indexes increase maintenance
and planning work.

## Verification Signals

- Measure reads for empty and saturated queues.
- Verify rows leave the index after processing and
  reappear after a legitimate reset.
- Check plan stability with the service parameter types.

### Reference

[SQL Server Filtered Indexes — technical documentation](https://learn.microsoft.com/en-us/sql/relational-databases/indexes/create-filtered-indexes)

## Anti-Patterns

- Forcing a filtered index for a query that also needs
  excluded rows.
- Creating one nearly identical index for every possible
  state.
