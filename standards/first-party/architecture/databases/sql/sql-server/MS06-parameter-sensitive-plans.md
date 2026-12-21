---
id: MS06
title: SQL Server Parameter Sensitive Plans
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related: [DB03, MS01]
---
# SQL Server Parameter Sensitive Plans

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Investigate a parameterized equality query
whose optimal plan varies with tenant
size.

### Related mechanisms

- [DB03 · SQL Server Query Store and Plan Regression](../DB03-sql-server-query-store-and-plan-regression.md)
- [MS01 · SQL Server Nonclustered Indexes with INCLUDE](MS01-sql-server-nonclustered-indexes-with-include.md)

## Normative Rules

- Confirm engine support and database
  compatibility level.
- Compare representative small and large
  tenants.
- Keep parameter types consistent with
  indexed columns.

## Boundary Constraints

SQL Server can cache a dispatcher and
multiple variants for eligible statements.

Eligibility depends on statistics and
query shape.

A variant per tenant is not guaranteed.

## Example

```sql
SELECT compatibility_level FROM sys.databases
WHERE database_id = DB_ID();
SELECT * FROM sys.query_store_query_variant;
```

On a supported fixture enable Query Store
and use compatibility level 160.

Execute the same typed query for a rare
key and a dominant key.

Capture actual plans.

### Decision table

| Observation | Action |
| --- | --- |
| Rows differ sharply by key | Compare eligible variants |
| Estimates are wrong for all keys | Review statistics and conversions |

### Operational response

Match variants to the parent query.

Compare estimated rows with actual counts
before adjusting statistics or removing
hints.

## Trade-offs

Variants reduce sensitivity to skew but
add plan cache entries and diagnostic
complexity.

## Verification Signals

Alternate keys under stable load.

Compare logical reads, spills and elapsed
time per key class.

### Technical reference

[SQL Server Parameter Sensitive Plans — learn.microsoft.com](https://learn.microsoft.com/en-us/sql/relational-databases/performance/parameter-sensitive-plan-optimization)

## Anti-Patterns

Forcing the fastest rare-key plan for
every tenant.
