---
id: A46
title: Read Models and Query Scaling
audience: [architect, code-review]
languages: [any]
technologies: []
tier: production
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A47]
---
# Read Models and Query Scaling

## Scope

A measured read bottleneck persists after query and index tuning.

## Normative Rules

1. Project committed events into a query-specific model.
2. Record a durable watermark and define a rebuild source.

## Boundary Constraints

Keep the write model authoritative. Expose lag and a policy for reads that require the latest revision.

## Example

```sql
INSERT INTO summary (id, revision, total) VALUES (:id, :rev, :total)
ON CONFLICT (id) DO UPDATE SET total = EXCLUDED.total, revision = EXCLUDED.revision
WHERE summary.revision < EXCLUDED.revision;
```

## Trade-offs

Denormalization accelerates queries but adds storage, replay and drift detection.

## Verification Signals

Rebuild a shadow projection under concurrent writes. Compare counts and revisions at a common watermark.

## Anti-Patterns

Allowing a search index to decide available stock.
