---
id: PG06
title: PostgreSQL ANALYZE and Column Statistics
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [DB02, PG05, PG01]
---
# PostgreSQL ANALYZE and Column Statistics

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Refresh planner statistics after a bulk load or a
distribution shift.
Use plan estimates to identify the column or
combination that needs better information.

### Related mechanisms

- [DB02 · PostgreSQL Execution Plans under Skew](../DB02-postgresql-execution-plans-under-skew.md)
- [PG05 · PostgreSQL Autovacuum Thresholds](PG05-postgresql-autovacuum-thresholds.md)
- [PG01 · PostgreSQL Multicolumn B-Tree Indexes](PG01-postgresql-multicolumn-b-tree-indexes.md)

## Normative Rules

- Capture the first node where estimated rows diverge
  from actual rows.
- Check the last analyze time and changes since that
  sample.
- Analyze the affected table or columns.
- Increase statistics targets only for a measured
  estimation problem.

## Boundary Constraints

ANALYZE samples data on large tables.
Repeated samples can differ.
A larger target can improve a skewed histogram but
cannot describe every relationship between columns.
Statistics do not create an access path.

## Example

```sql
SELECT last_analyze, last_autoanalyze, n_mod_since_analyze
FROM pg_stat_user_tables WHERE relname = 'orders';
ALTER TABLE public.orders ALTER COLUMN status SET STATISTICS 500;
ANALYZE public.orders (status, tenant_id);
```

The target is illustrative.
Save the previous target before changing it.
Inspect pg_stats for null fraction, distinct estimates
and common values using the correct schema.
Keep sensitive values out of shared diagnostic reports.

### Diagnostics

Compare estimates for rare and common statuses.
If each column looks accurate alone but their
conjunction does not, evaluate extended statistics for
that combination.
Analyze the table again after defining the statistics
object.

### Operational response

Restore the prior target if planning cost rises without
a useful improvement.
Refresh statistics after rollback.
For partitioned queries verify whether the parent also
needs an explicit analyze after child-only updates.

## Trade-offs

More detailed statistics consume catalog space,
analysis time and planning work.
A full table analyze can compete with ingestion.
Column-specific analysis leaves other columns
unchanged.

## Verification Signals

- Compare estimates and measured execution across a
  representative parameter set.
- Check planning time, buffer reads and downstream join
  choices.
- Retest after the next bulk import.

### Reference

[PostgreSQL ANALYZE and Column Statistics — technical documentation](https://www.postgresql.org/docs/current/sql-analyze.html)

## Anti-Patterns

- Running VACUUM alone to fix a stale histogram.
- Raising the global target to correct a single skewed
  column.
