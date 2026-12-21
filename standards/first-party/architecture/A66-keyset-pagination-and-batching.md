---
id: A66
title: Keyset Pagination and Batching
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: core
maturity: reference
evidence:
  - repo: agent-harness-next
    path: issues/834
    kind: spec
related:
  - A08
---
# Keyset Pagination and Batching

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A08 · Persistence with an ORM](A08-persistence-orm.md)
- [T01 · Redis Sorted Sets for Bounded Ordered Indexes](technologies/T01-redis-sorted-sets-for-bounded-ordered-indexes.md)
- [T05 · OpenSearch Point-in-Time Pagination](technologies/T05-opensearch-point-in-time-pagination.md)

A list or export exceeds a safe response size.

## Normative Rules

1. Choose a stable indexed tuple with a unique final key and explicit
   null policy.
2. Bind the opaque cursor to the sort order, filters and tenant.
3. Validate the page limit before decoding expensive input.

## Boundary Constraints

Read a bounded extra row to detect continuation.
For a previous page reverse the comparison and database order, then
restore display order.
Gather child IDs from the selected page and load them in batches.

## Example

```sql
SELECT created_at, id FROM orders
WHERE tenant = :tenant AND (created_at, id) < (:time, :id)
ORDER BY created_at DESC, id DESC LIMIT :page_size;
```

### Ties across page boundaries

#### Arrange

Seed five records sharing a timestamp and sort by timestamp and unique
ID in the same direction.
Read the first two.

#### Exercise the boundary

Use the last returned pair as the exclusive cursor.
Insert a newer row and fetch the remaining pages without changing
filters.

#### Inspect the outcome

Each original ID appears once in the stable range.
A cursor containing just the timestamp would skip the remaining ties.

### C04 · API Contract Examples

Record method, path, authentication, request model and every documented
outcome.
Separate a synchronous representation from an asynchronous acceptance.
Include the terminal page and invalid cursor case.
Follow A07 for each host's status mapping.

### C11 · Performance Checklist

Write down page size, request mix, expected SQL and RPC counts and pool
limits.
Check the query plan, response compression and connection reuse.
Measure both common and worst supported inputs.
Keep waits and retries inside the end-to-end budget.

### A08 · Persistence with an ORM

When a bulk update bypasses the tracker, compare the expected version in
SQL and refresh or discard any tracked copy.
Keep conversions for owned values and identifiers in the adapter.

Compare the affected row count with the requested transition.
Verify a stale tracked entity cannot overwrite the new version during a
subsequent flush.

## Trade-offs

Keyset traversal avoids deep offsets but cannot jump to an arbitrary
page without an anchor.

## Verification Signals

Test equal timestamps, deletion at a boundary, reversed navigation and a
cursor from another tenant.
Compare database round trips for one and fifty parents.

[Catalog evidence, A66](https://github.com/PVMalove/agent-harness-next/issues/834)
Round-trip a cursor and compare its sort fields with the next page predicate.

## Anti-Patterns

Running one child query per item after a large OFFSET scan.
