---
id: DB03
title: SQL Server Query Store and Plan Regression
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [mssql]
tier: production
maturity: theory-only
evidence: []
related:
  - A73
---
# SQL Server Query Store and Plan Regression

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [DO02 · Canary Analysis and Release Decisions](../../devops/DO02-canary-analysis-and-release-decisions.md)
- [OB04 · Latency Histograms and Fleet Percentiles](../../observability/OB04-latency-histograms-and-fleet-percentiles.md)

A deployment changes tail latency for one SQL Server
statement.
Use Query Store history to separate a plan change
from more executions, larger inputs or blocking.

See [A73 · Runtime Profiling and Diagnostics](../../A73-runtime-profiling-and-diagnostics.md).

- [MS01 · SQL Server Nonclustered Indexes with INCLUDE](sql-server/MS01-sql-server-nonclustered-indexes-with-include.md)
- [MS02 · SQL Server Filtered Indexes](sql-server/MS02-sql-server-filtered-indexes.md)
- [MS03 · SQL Server Index Maintenance Decisions](sql-server/MS03-sql-server-index-maintenance-decisions.md)
- [MS04 · SQL Server UPDLOCK and READPAST Queue Claims](sql-server/MS04-sql-server-updlock-and-readpast-queue-claims.md)

## Normative Rules

- The operator must verify that Query Store is
  collecting current data in the target database.
- Record the query ID, plan IDs, capture interval and
  deployment time.
- Compare equivalent workload periods.
- The reviewer must document an expiry condition for
  any forced plan.

## Boundary Constraints

Runtime statistics aggregate executions.
Weight interval means by execution count and keep
failed executions separate.
Use application traces for request percentiles.
A plan history cannot recover individual sample
latencies from an average.

## Example

```sql
SELECT query_id, plan_id, is_forced_plan,
       last_force_failure_reason_desc
FROM sys.query_store_plan
WHERE query_id = 42;
```

Replace 42 with the observed query ID.
Join runtime statistics by plan_id and intervals by
runtime_stats_interval_id.
Compare CPU, duration and logical reads per
execution.
Inspect the plan for a changed join, lookup count or
memory grant.

### Failure exercise

Replay a small and a large parameter value using the
service connection settings.
Check blocking and resource waits before attributing
the slowdown to compilation.
Confirm that the previous plan still fits the current
schema.

### Recovery and acceptance

If the prior plan wins across representative inputs,
test temporary forcing in staging.
Verify the effective plan and forcing failure reason.
Remove the override after the durable index,
statistics or query change passes the same replay.

## Trade-offs

Forcing can restore service quickly while masking a
parameter-sensitive query.
Retaining more history consumes database space.
Monitor the actual capture state so that a full store
does not silently end the comparison.

## Verification Signals

- Compare execution counts, CPU and logical reads
  across intervals before and after mitigation.
- Confirm that rare inputs remain within their
  deadline.
- Demonstrate a rollback by removing the force in a
  controlled environment.

### Technical reference

[SQL Server Query Store and Plan Regression — source documentation](https://learn.microsoft.com/en-us/sql/relational-databases/performance/monitoring-performance-by-using-the-query-store)

## Anti-Patterns

- Selecting the plan with the lowest historical mean
  from one execution.
- Assuming that a requested force always succeeds
  after schema changes.
