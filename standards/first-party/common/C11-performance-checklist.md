---
id: C11
title: Performance Checklist
audience:
  - architect
  - developer
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements:
  - A43
  - A66
---
# Performance Checklist

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A43 · Scaling Strategy and Proportionality](../architecture/A43-scaling-strategy-and-proportionality.md)
- [A66 · Keyset Pagination and Batching](../architecture/A66-keyset-pagination-and-batching.md)

A feature changes query count, payload size, concurrency or a remote
call path.

## Implementation Rules

1. Write down page size, request mix, expected SQL and RPC counts and
   pool limits.
2. Check the query plan, response compression and connection reuse.
3. Measure both common and worst supported inputs.
4. Keep waits and retries inside the end-to-end budget.

## Good Example

Fetch one page and load its child records in one batch.
Compare compressed and plain response size and test HTTP/2
multiplexing where supported.

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT id FROM orders WHERE customer_id = 42 ORDER BY id DESC LIMIT 50;
```

### Finding the limiting resource

#### Arrange

Record completed requests, queue time, CPU and pool waits at a fixed
offered rate.
Keep the request mix unchanged.

#### Exercise the boundary

Add one application replica without increasing the database allowance.
Check whether work moves from an application queue to a connection
queue.

#### Inspect the outcome

Keep the change only if useful throughput or latency improves within
the resource budget.
Otherwise isolate the shared bottleneck.

### A43 · Scaling Strategy and Proportionality

Fix an unindexed filter or unbounded query before introducing a
replica.
Use a projection for a different read shape.
Shard only when a single tuned store cannot satisfy the measured
requirement.

Run the same dataset and arrival profile before and after the change.
Check p99, error rate, saturation, cost and recovery complexity
together.

### A66 · Keyset Pagination and Batching

Read a bounded extra row to detect continuation.
For a previous page reverse the comparison and database order, then
restore display order.
Gather child IDs from the selected page and load them in batches.

Test equal timestamps, deletion at a boundary, reversed navigation and
a cursor from another tenant.
Compare database round trips for one and fifty parents.

## Anti-Pattern

Returning every row and lazy-loading a relationship during
serialization.

## Verification

Compare single-item and full-page workloads.
Record p95, p99, errors, queue time and bytes returned.
Reject linear per-row round trips when one bounded batch can supply
the same values.
