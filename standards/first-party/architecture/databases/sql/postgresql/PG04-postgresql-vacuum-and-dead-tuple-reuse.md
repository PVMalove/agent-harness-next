---
id: PG04
title: PostgreSQL VACUUM and Dead Tuple Reuse
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG05, PG06, A67]
---
# PostgreSQL VACUUM and Dead Tuple Reuse

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Use ordinary VACUUM to reclaim reusable space after updates
and deletes.
Separate tuple cleanup, planner statistics and physical file
shrinkage when interpreting results.

### Related mechanisms

- [PG05 · PostgreSQL Autovacuum Thresholds](PG05-postgresql-autovacuum-thresholds.md)
- [PG06 · PostgreSQL ANALYZE and Column Statistics](PG06-postgresql-analyze-and-column-statistics.md)
- [A67 · Database Maintenance and Retention](../../../A67-database-maintenance-and-retention.md)

## Normative Rules

- Identify the table and the oldest snapshot that can still
  see prior versions.
- Estimate dead rows and check recent automatic maintenance.
- Run VACUUM outside a transaction block.
- Schedule work within the available disk bandwidth.

## Boundary Constraints

MVCC keeps old versions while a snapshot can still need
them.
Ordinary vacuum generally makes space reusable inside the
relation.
File size can remain unchanged.
VACUUM FULL rewrites the table with an exclusive lock and
needs extra disk.

## Example

```sql
SELECT n_live_tup, n_dead_tup, last_vacuum, last_autovacuum
FROM pg_stat_user_tables
WHERE relid = 'public.jobs'::regclass;
VACUUM (VERBOSE) public.jobs;
SELECT pg_total_relation_size('public.jobs');
```

Run each statement separately.
The tuple counts are estimates.
Inspect verbose output for rows that remain nonremovable.
The visibility map can allow later index-only scans to skip
heap visits.

### Diagnostics

Inspect pg_stat_progress_vacuum while work runs.
If cleanup makes little progress, check old transactions,
prepared transactions, replica feedback and replication slot
horizons.
Distinguish a pinned horizon from insufficient worker
throughput.

### Operational response

Resolve the cause with the owner of the blocking workload.
Never discard a replication slot without checking recovery
requirements.
Repeat ordinary vacuum after the horizon advances and
compare reuse over another write cycle.

## Trade-offs

More frequent cleaning increases background I/O.
Delayed cleaning increases table and index work.
A rewrite needs a separately approved maintenance window and
cannot replace routine vacuum.

## Verification Signals

- Compare removable rows, heap fetches and subsequent file
  growth at the same write rate.
- Confirm readers and writers can progress.
- Monitor transaction ID age independently of dead row
  count.

### Reference

[PostgreSQL VACUUM and Dead Tuple Reuse — technical documentation](https://www.postgresql.org/docs/current/sql-vacuum.html)

## Anti-Patterns

- Scheduling VACUUM FULL after every purge.
- Treating unchanged file size as proof that ordinary vacuum
  failed.
