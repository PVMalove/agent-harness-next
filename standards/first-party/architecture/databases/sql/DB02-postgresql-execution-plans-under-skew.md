---
id: DB02
title: PostgreSQL Execution Plans under Skew
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related:
  - A21
---
# PostgreSQL Execution Plans under Skew

## Scope

[N02 · Technology and Operations Reading Map](../../navigation/N02-reading-map.md)

- [T06 · PostgreSQL Logical Decoding and CDC Checkpoints](../../technologies/T06-postgresql-logical-decoding-and-cdc-checkpoints.md)
- [DB07 · pgvector Recall and Filtered Nearest Neighbors](../vector/DB07-pgvector-recall-and-filtered-nearest-neighbors.md)

A tenant-specific query meets its latency target on
average but stalls for the largest accounts.
Compare work done by the plan with the cardinality
expected by the planner.

See [A21 · PostgreSQL as a System of Record](../../A21-data-store-postgresql.md).

- [PG01 · PostgreSQL Multicolumn B-Tree Indexes](postgresql/PG01-postgresql-multicolumn-b-tree-indexes.md)
- [PG02 · PostgreSQL Partial Index Predicates](postgresql/PG02-postgresql-partial-index-predicates.md)
- [PG03 · PostgreSQL Concurrent Index Creation](postgresql/PG03-postgresql-concurrent-index-creation.md)
- [PG06 · PostgreSQL ANALYZE and Column Statistics](postgresql/PG06-postgresql-analyze-and-column-statistics.md)

## Normative Rules

- The reviewer must preserve parameter values, data
  distribution and statistics age for the comparison.
- The operator must capture estimated plans before
  executing expensive probes.
- The team must test the query through the same
  prepared statement path used by the application.

## Boundary Constraints

EXPLAIN ANALYZE executes the statement.
Use an isolated copy with representative statistics
and a statement timeout.
A rollback cannot undo every external effect of a
function.
Capture actual plans for read-only queries only after
checking their side effects.

## Example

```sql
EXPLAIN (ANALYZE, BUFFERS, TIMING OFF)
SELECT id, created_at FROM orders
WHERE tenant_id = 42 AND status = 'open'
ORDER BY created_at DESC, id DESC LIMIT 50;
```

Compare estimated and actual rows at the first
divergent node.
For repeated inner scans multiply actual rows per
loop by loops to estimate work.
Parent buffer totals include children.
Avoid summing them across the tree.

### Failure exercise

Create one tenant with many open orders and another
with very few.
Replay both before and after refreshing statistics.
Inspect rows removed by filters, buffer reads and
temporary file activity.

### Recovery and acceptance

Try an index on tenant_id, status, created_at and id
in the fixture.
Check whether the plan can stop after fifty matches.
Compare storage cost and write throughput with the
original plan.

## Trade-offs

A sequential scan can win when much of the table
qualifies.
A covering index consumes memory and increases write
work.
Optimizing one account can hurt the rest under a
shared plan.

## Verification Signals

- Record execution latency by tenant size class and
  compare warm and cold reads.
- Check the result order with duplicate timestamps.
- Repeat with realistic connection reuse and
  concurrent writers.

### Technical reference

[PostgreSQL Execution Plans under Skew — source documentation](https://www.postgresql.org/docs/current/using-explain.html)

## Anti-Patterns

- Forcing a scan type globally after one slow query.
- Treating planner costs as milliseconds or counting
  inclusive buffer totals twice.
