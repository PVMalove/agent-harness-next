---
id: MS03
title: SQL Server Index Maintenance Decisions
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related: [MS01, DB03, PG04]
---
# SQL Server Index Maintenance Decisions

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Decide whether to reorganize, rebuild or leave a rowstore
index unchanged.
Start from query impact and page density.
Separate index layout problems from a plan regression or stale
statistics.

### Related mechanisms

- [MS01 · SQL Server Nonclustered Indexes with INCLUDE](MS01-sql-server-nonclustered-indexes-with-include.md)
- [DB03 · SQL Server Query Store and Plan Regression](../DB03-sql-server-query-store-and-plan-regression.md)
- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](../postgresql/PG04-postgresql-vacuum-and-dead-tuple-reuse.md)

## Normative Rules

- Collect partition-level measurements for the affected index.
- Inspect workload shape, page count, density and
  fragmentation.
- Estimate transaction log growth and replica redo capacity.
- Select a maintenance method supported by the deployed
  edition and index type.

## Boundary Constraints

A small index can show high fragmentation with little
measurable cost.
Low page density can increase reads even when fragmentation is
low.
Reorganization operates on leaf pages and does not update
statistics.

## Example

```sql
SELECT index_id, partition_number, page_count,
       avg_fragmentation_in_percent, avg_page_space_used_in_percent
FROM sys.dm_db_index_physical_stats(
  DB_ID(), OBJECT_ID(N'dbo.Orders'), NULL, NULL, 'SAMPLED')
WHERE index_level = 0 AND page_count > 0
  AND index_type_desc IN ('CLUSTERED INDEX', 'NONCLUSTERED INDEX')
  AND alloc_unit_type_desc = 'IN_ROW_DATA';
```

Verify the object exists before running the function because a
null object ID can widen the scan.
Check permissions and run the diagnostic under a resource
budget.
Compare the result with Query Store data for affected reads.

### Diagnostics

On a restored copy compare statistics maintenance alone with
targeted reorganization or rebuild.
Capture scan latency, write blocking and log generation.
Inspect page splits before changing fill factor.

### Operational response

Stop scheduling additional work when log or replica headroom
falls below the operational reserve.
Check the actual state of a paused resumable build before
restarting it.
Maintain a separate plan for the required schema locks.

This sample excludes heaps and off-row allocation units.
Check the [physical statistics columns](https://learn.microsoft.com/en-us/sql/relational-databases/system-dynamic-management-objects/sys-dm-db-index-physical-stats-transact-sql) before comparing partitions.

## Trade-offs

Rebuilds can restore density but require extra resources.
Online operations still have lock phases.
A lower fill factor reserves insertion space at the cost of
more pages for current data.

## Verification Signals

- Compare identical query populations before and after
  maintenance.
- Record duration, reads, page density and replica catch-up
  time.
- Keep a no-action baseline to detect benefits caused only by
  cache warming.

### Reference

[SQL Server Index Maintenance Decisions — technical documentation](https://learn.microsoft.com/en-us/sql/relational-databases/indexes/reorganize-and-rebuild-indexes)

## Anti-Patterns

- Applying fixed fragmentation percentages to every table.
- Rebuilding all indexes during an unrelated blocking
  incident.
