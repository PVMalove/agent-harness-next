---
id: PG01
title: PostgreSQL Multicolumn B-Tree Indexes
audience:
  - architect
  - developer
  - code-review
languages: [any]
technologies: [postgresql]
tier: production
maturity: theory-only
evidence: []
related: [DB02, PG02, PG03]
---
# PostgreSQL Multicolumn B-Tree Indexes

## Scope

Design an access path for a frequent equality lookup
followed by a range or ordered page.
Capture the projection, predicates, ordering and expected
page size before choosing columns.

[N05 · Database and Infrastructure Operations](../../../navigation/N05-reading-map.md)

### Related mechanisms

- [DB02 · PostgreSQL Execution Plans under Skew](../DB02-postgresql-execution-plans-under-skew.md)
- [PG02 · PostgreSQL Partial Index Predicates](PG02-postgresql-partial-index-predicates.md)
- [PG03 · PostgreSQL Concurrent Index Creation](PG03-postgresql-concurrent-index-creation.md)

## Normative Rules

- Put the equality prefix used by the target query first.
- Align subsequent keys with the range and requested
  order.
- Append a unique tie breaker to make page boundaries
  deterministic.
- Check other important queries that use a shorter
  prefix.

## Boundary Constraints

A constraint on a later key may filter index entries
without narrowing the entire scan.
Do not rely on skip scans without plan evidence.
INCLUDE columns provide payload and cannot establish key
order.

## Example

```sql
CREATE INDEX orders_recent_idx ON orders
  (tenant_id, created_at DESC, id DESC) INCLUDE (total);
EXPLAIN (ANALYZE, BUFFERS)
SELECT id, created_at, total FROM orders
WHERE tenant_id = 7
ORDER BY created_at DESC, id DESC LIMIT 50;
```

The equality fixes one tenant.
The next two keys provide the requested order.
A covering index enables an index-only plan when
visibility permits it.
Check Heap Fetches before assuming table reads
disappeared.

### Diagnostics

Read the first scan node, rows removed by filter and
shared buffers.
Compare a high-volume tenant with a sparse one.
For later pages add a strict tuple comparison against the
last timestamp and ID.

### Operational response

If the plan sorts many rows first, compare sort
directions, null order and expression types.
Refresh stale statistics before changing the index.
Test removal of a redundant prefix only after checking
other workloads.

## Trade-offs

Including total can save reads but increases leaf size
and write work when totals change.
A narrow index may win on a frequently updated table.

## Verification Signals

- Compare page latency, blocks touched, index size and
  insert throughput with identical data.
- Assert complete results across duplicate timestamps.
- Check both cold and warm reads.

### Reference

[PostgreSQL Multicolumn B-Tree Indexes — technical documentation](https://www.postgresql.org/docs/current/indexes-multicolumn.html)

## Anti-Patterns

- Leading with a low-selectivity flag that the query
  never constrains.
- Adding every projected column without measuring heap
  access.
