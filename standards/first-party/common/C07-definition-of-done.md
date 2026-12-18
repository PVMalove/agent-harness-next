---
id: C07
title: Definition of Done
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
  - A17
  - A19
---
# Definition of Done

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)
- [A19 · Decision Records](../architecture/A19-decision-records.md)

Decide whether a change has enough evidence for review.

## Implementation Rules

1. List acceptance criteria, changed contracts and affected consumers.
2. Record commands against the candidate revision.
3. Include failing-then-passing regression evidence for a defect,
   migration compatibility for schema changes and explicit remaining
   risks.

## Good Example

A migration report lists the old and new reader tests, the backfill
checkpoint and the release that can safely drop the column.

```sh
git rev-parse HEAD
git diff --check origin/integration/orders...HEAD
make check
```

### Catching a missing commit

#### Arrange

Arrange a persisted aggregate through a fixture and invoke its handler
in a separate scope.

#### Exercise the boundary

Suppress the commit in a test double or mutation.
Compare the returned response with a fresh database read.

#### Inspect the outcome

An invariant test may still pass.
The adapter test must detect missing durable state without depending on
test order.

### A17 · Testing Strategy

Make boundaries executable.
Inspect imports or assembly references, validate each host's dependency
graph and include a deliberately invalid fixture to prove the check
detects the breach.

Run the domain suite with external clients absent.
Run the integration case against the target database engine, including
the provider-specific concurrency conflict.

### A19 · Decision Records

Include trigger, evidence, options, constraints, selected behavior,
rejected alternatives and consequences.
Record who accepts the decision and what observation requires
reconsideration.

Follow one requirement to its active ADR and implementation test.
Check a superseding record links back and the earlier decision remains
readable.

### Review against A17

Classify each rule by the lowest level that can disprove it.
Use pure tests for aggregate transitions, a real provider for SQL
semantics, loopback HTTP for binding and a cross-service test for
delivery.

A small integration suite takes longer per case but catches mapping
errors that mocks hide.

## Anti-Pattern

Claiming a green build from a different commit after a last-minute fix.

## Verification

Compare the tested revision and the proposed head.
Check that each acceptance criterion has a result or an explicit
unverified entry.
Require a rollback owner for a production-affecting change.
