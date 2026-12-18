---
id: A70
title: Legacy Migration with a Strangler Facade and Shadow Reads
audience:
  - architect
  - code-review
languages:
  - any
technologies: []
tier: production
maturity: theory-only
evidence: []
related:
  - A01
---
# Legacy Migration with a Strangler Facade and Shadow Reads

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A01 · Bounded Contexts](A01-bounded-contexts.md)

A legacy capability must move without a single cutover.

This design has no verified implementation in the reference set.
Test it before adoption.

## Normative Rules

1. For a proposed migration define one route, a reversible cohort
   selector, comparison fields and a stop condition.
2. Prove that mirroring cannot issue a second business effect
   before enabling it.

## Boundary Constraints

Run shadow reads outside the response-critical path.
Remove identifying data and normalize timestamps or generated IDs
before comparing.
Keep the legacy writer authoritative until reconciliation and
cutover are explicit.

## Example

[Python](references/A70.py.txt) · [C#](references/A70.cs.txt)

### Comparing an old and new reader

#### Arrange

Select an anonymized sample and a stable source revision.
Keep the original reader authoritative during comparison.

#### Exercise the boundary

Suppress side effects in the candidate.
Normalize only declared nondeterministic fields and compare
authorization, record IDs and totals.

#### Inspect the outcome

Investigate mismatches by category before shifting traffic.
Restore the original route if a difference affects access or
financial values.

### A01 · Bounded Contexts

Order stores the agreed price and requests a reservation.
Inventory owns available quantity and decides whether to reserve.
A new reservation worker still belongs to Inventory.

Trace the rejected reservation back to Order.
Verify that no Order process can modify the stock table.

### Design review

Route a bounded cohort through a strangler facade.
Run the candidate in shadow mode and compare normalized responses
before promotion.

Keep one authoritative writer.
Block external effects from shadow traffic and redact mirrored
data.

Replay a purchase with a divergent result.
Record the difference and verify one charge and immediate route
rollback.

## Trade-offs

Parallel execution increases capacity needs but exposes contract
differences early.

## Verification Signals

In a rehearsal inject a divergent reply, a timeout and a duplicate
write attempt.
Require visible differences, a bounded queue, one actual write and
immediate routing rollback.

## Anti-Patterns

Letting both implementations send customer notifications.
