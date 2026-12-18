---
id: A66
title: Keyset Pagination and Batching
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A08]
---
# Keyset Pagination and Batching

## Scope

A list or export exceeds a safe response size.

## Normative Rules

1. Sort by an indexed tuple with a unique tie breaker.
2. Encode direction, filter scope and last tuple in a validated cursor.

## Boundary Constraints

Use strict tuple comparisons. Reverse both order and comparison for backward traversal and batch related reads.

## Example

```sql
SELECT created_at, id FROM orders
WHERE tenant = :tenant AND (created_at, id) < (:time, :id)
ORDER BY created_at DESC, id DESC LIMIT :page_size;
```

## Trade-offs

Keyset traversal avoids deep offsets but cannot jump to an arbitrary page without an anchor.

## Verification Signals

Page forward and back across duplicate timestamps. Check boundary IDs and query count per page.

## Anti-Patterns

Running one child query per item after a large OFFSET scan.
