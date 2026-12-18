---
id: A47
title: Consistency Model
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A11]
---
# Consistency Model

## Scope

Different operations tolerate different degrees of staleness.

## Normative Rules

1. Define consistency per operation.
2. Serialize contested reservations and set an explicit freshness bound for browsing.

## Boundary Constraints

During a partition, reject writes that cannot prove the invariant. Mark pending or stale views visibly.

## Example

```json
{"state":"pending","accepted_revision":19,"visible_revision":17}
```

## Trade-offs

Coordination protects critical state but increases latency even under healthy conditions.

## Verification Signals

Delay replication after payment. Prevent a second charge and display the pending revision.

## Anti-Patterns

Promising immediate global consistency for every search result.
