---
id: MS01
title: SQL Server Nonclustered Indexes with INCLUDE
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related: [MS02, MS03, DB03]
---
# SQL Server Nonclustered Indexes with INCLUDE

## Scope

Cover a frequent read whose actual execution plan shows
repeated key lookups.
Separate columns that determine the seek or ordering from
values returned only in the projection.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [MS02 · SQL Server Filtered Indexes](MS02-sql-server-filtered-indexes.md)
- [MS03 · SQL Server Index Maintenance Decisions](MS03-sql-server-index-maintenance-decisions.md)
- [DB03 · SQL Server Query Store and Plan Regression](../DB03-sql-server-query-store-and-plan-regression.md)

## Normative Rules

- Use search and sort columns as index keys.
- Put small frequently selected payload columns in INCLUDE.
- Account for the clustered key carried by the nonclustered
  index.
- Validate against realistic parameter distributions.

## Boundary Constraints

Included columns reside at the leaf level.
They cannot supply a new seek prefix or an ordered
traversal.
A covering index can still require a large scan if the
leading predicate has poor selectivity.

## Example

```sql
CREATE NONCLUSTERED INDEX IX_Orders_Recent
ON dbo.Orders (TenantId, CreatedAt DESC, Id DESC)
INCLUDE (Total, Currency);
SET STATISTICS IO ON;
SELECT TOP (50) Id, Total, Currency FROM dbo.Orders
WHERE TenantId = 7 ORDER BY CreatedAt DESC, Id DESC;
SET STATISTICS IO OFF;
```

Inspect actual rows, logical reads, residual predicates and
key lookups.
Compare the same statement with a narrow candidate in a
restored database.
Keep the TOP value and input distribution stable.

### Diagnostics

Test an unusually large tenant.
If the plan reads many rows despite a seek, compare seek
predicates with residual filters.
Check for implicit conversions between bound parameters and
indexed columns.

### Operational response

Review the write workload before keeping both indexes.
Record the old definition and dependencies before
consolidation.
Restore the narrower layout when extra leaf maintenance
outweighs saved lookups.

## Trade-offs

Covering a query can reduce random reads.
Wide values lower page density and increase log traffic
during updates.
A narrow lookup can be cheaper when a statement returns
very few rows.

## Verification Signals

- Compare logical reads, CPU, elapsed duration, log volume
  and page count.
- Include changes to an included column.
- Verify ordered output for equal timestamps and after
  fresh compilation.

### Reference

[SQL Server Nonclustered Indexes with INCLUDE — technical documentation](https://learn.microsoft.com/en-us/sql/relational-databases/indexes/create-indexes-with-included-columns)

## Anti-Patterns

- Including large text fields by default.
- Interpreting the presence of an Index Seek as a complete
  performance verdict.
