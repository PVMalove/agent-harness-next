---
id: A19
title: Decision Records
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A18]
---
# Decision Records

## Scope

A durable decision changes ownership, interfaces or operational risk.

## Normative Rules

1. Record context, alternatives, decision, consequences and a review trigger.
2. Move a proposed ADR to accepted only after review.

## Boundary Constraints

A replacement ADR must link to the superseded record. Preserve the original rationale.

## Example

```text
ADR 12 — Keep search asynchronous
Status: accepted
Alternative: synchronous indexing on write
Cost: results can lag
Review trigger: p99 lag exceeds 5 seconds
```

## Trade-offs

A short history reduces repeated debate but requires status maintenance.

## Verification Signals

Follow the decision chain for broker selection. Identify one active choice and its constraints.

## Anti-Patterns

Rewriting the original decision to hide a rejected approach.
