---
id: PG05
title: PostgreSQL Autovacuum Thresholds
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [PG04, PG06, A67]
---
# PostgreSQL Autovacuum Thresholds

## Scope

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

Tune automatic maintenance for a high-churn table whose
dead versions accumulate faster than workers remove
them.
Start from observed churn and completed vacuum duration.

### Related mechanisms

- [PG04 · PostgreSQL VACUUM and Dead Tuple Reuse](PG04-postgresql-vacuum-and-dead-tuple-reuse.md)
- [PG06 · PostgreSQL ANALYZE and Column Statistics](PG06-postgresql-analyze-and-column-statistics.md)
- [A67 · Database Maintenance and Retention](../../../A67-database-maintenance-and-retention.md)

## Normative Rules

- Capture effective server defaults and table overrides.
- Estimate the update and delete threshold from the base
  threshold plus scale factor times estimated rows.
- Check version-specific caps and separate insert
  triggers.
- Keep freeze protection enabled.

## Boundary Constraints

Crossing a trigger makes work eligible.
It does not reserve a worker or guarantee an immediate
start.
Worker availability, cost delay, competing tables and
old snapshots can dominate the result.

## Example

```sql
SELECT reltuples, reloptions FROM pg_class
WHERE oid = 'public.jobs'::regclass;
ALTER TABLE public.jobs SET (
  autovacuum_vacuum_threshold = 1000,
  autovacuum_vacuum_scale_factor = 0.01
);
```

At ten million estimated rows these example settings
yield roughly 101000 changed tuples before other trigger
rules.
At 5000 dead versions per second the nominal interval is
about twenty seconds.
Compare it with actual cleaning time.

### Diagnostics

Sample last_autovacuum, autovacuum_count and n_dead_tup
over several cycles.
Inspect worker activity and progress views.
A growing backlog while workers remain busy suggests a
throughput problem rather than a trigger problem.

### Operational response

If the change increases foreground latency, restore
recorded overrides.
RESET returns a setting to inheritance and is correct
only when the prior value was inherited.
Address long transactions before increasing worker
aggressiveness.

## Trade-offs

Smaller thresholds can smooth cleanup bursts.
Excessive frequency adds scans and competes with other
tables.
A table-specific setting narrows the impact of tuning.

## Verification Signals

- Graph dead tuple estimates against completions and
  write volume.
- Check p99 commit time, storage latency and freeze age.
- Repeat through peak ingestion and a quiet interval.

### Reference

[PostgreSQL Autovacuum Thresholds — technical documentation](https://www.postgresql.org/docs/current/routine-vacuuming.html)

## Anti-Patterns

- Applying one scale factor to every table.
- Disabling autovacuum to hide an I/O spike without a
  replacement maintenance plan.
