---
id: A19
title: Decision Records
audience:
  - architect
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
related:
  - A18
---
# Decision Records

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A18 · Proportionate Reliability](A18-proportionate-reliability.md)

A durable decision changes ownership, interfaces or operational risk.

## Normative Rules

1. Create an ADR when a decision constrains several services, changes a
   public contract or makes rollback expensive.
2. Keep routine local edits in the change description.

## Boundary Constraints

Include trigger, evidence, options, constraints, selected behavior,
rejected alternatives and consequences.
Record who accepts the decision and what observation requires
reconsideration.

## Example

```text
ADR 12 — Keep search asynchronous
Status: accepted
Alternative: synchronous indexing on write
Cost: results can lag
Review trigger: p99 lag exceeds 5 seconds
```

### Revisiting a decision

#### Arrange

Find the assumption that justified keeping a query on the primary.
Capture current peak latency and pool wait.

#### Exercise the boundary

Measure a replica candidate against the same traffic and the maximum
acceptable read delay.
Record consistency exceptions.

#### Inspect the outcome

Keep the original rationale visible.
If evidence justifies a change, link a superseding decision with the
rollout and reversal conditions.

### C07 · Definition of Done

List acceptance criteria, changed contracts and affected consumers.
Record commands against the candidate revision.
Include failing-then-passing regression evidence for a defect, migration
compatibility for schema changes and explicit remaining risks.

### C18 · Postmortem and RFC Template

Write the postmortem first.
Record UTC impact, detection, trigger, contributing conditions,
recovery, evidence and owned prevention actions.
Use a separate RFC for alternatives, constraints, costs, rollout gates
and rollback.
Link the accepted decision through A19.

### A18 · Proportionate Reliability

A search view can be rebuilt from committed data.
A session must fail closed if identity cannot be established.
An uncertain payment needs reconciliation using its original identifier.

Disable each dependency separately.
Verify which operations survive, what the user sees, what gets retried
and how operators detect unreconciled work.

## Trade-offs

A short history reduces repeated debate but requires status maintenance.

## Verification Signals

Follow one requirement to its active ADR and implementation test.
Check a superseding record links back and the earlier decision remains
readable.

## Anti-Patterns

Rewriting the original decision to hide a rejected approach.
