---
id: C11
title: Performance Checklist
audience: [architect, developer, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
implements: [A43, A66]
---
# Performance Checklist

## Scope

A route could amplify database or network work.

## Implementation Rules

1. Set a page cap and query budget.
2. Check indexes, pool wait, response bytes and tail latency at expected concurrency.

## Good Example

Fetch one page and load its child records in one batch. Compare compressed and plain response size and test HTTP/2 multiplexing where supported.

```sql
EXPLAIN (ANALYZE, BUFFERS)
SELECT id FROM orders WHERE customer_id = 42 ORDER BY id DESC LIMIT 50;
```

## Anti-Pattern

Returning every row and lazy-loading a relationship during serialization.

## Verification

Compare query counts for 1 and 50 rows. Inspect the plan with representative data and check p99 against the target.
