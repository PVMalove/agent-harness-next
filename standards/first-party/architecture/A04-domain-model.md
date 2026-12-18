---
id: A04
title: Domain Model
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
    path: standards/first-party/architecture/references/A04.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A04.cs.txt
    kind: code
related:
  - A09
---
# Domain Model

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A09 · Unit of Work](A09-unit-of-work.md)

Several values must change together to preserve a business rule.

## Normative Rules

1. Classify each field as identity, immutable value or mutable aggregate
   state.
2. Keep creation, restoration and event application as distinct
   operations.

## Boundary Constraints

Create validates new input.
Restore reads a snapshot and an optional event tail.
A transition validates the current state before it appends a pending
event.
Drain pending events into the transaction once.

## Example

[Python](references/A04.py.txt) · [C#](references/A04.cs.txt)

### Restoring a reservation

#### Arrange

Persist a snapshot with five available units at revision ten.
Append a reservation of two at revision eleven.

#### Exercise the boundary

Restore through eleven and reject a request for four.
Save the aggregate without further changes.

#### Inspect the outcome

Expect three units, revision eleven and no new events.
A revision increment indicates that restoration or rejection entered the
pending list.

### S02 · C# — Domain Entities

Create the aggregate through a factory.
Return an explicit domain failure for a rejected quantity.
Apply accepted events to state before exposing them to the unit of work.
Restore persisted facts without adding pending events.

### P02 · Python — Domain Entities

Keep the aggregate and value types in core/domain.
Compare entities by their typed identity and compare immutable values by
their contents.
Validate creation before assigning identity or collecting an event.
Reconstitute existing state without calling the new-entity transition.
Return a typed failure on an invalid operation.

### C05 · Vertical Slice Recipe

Write the rejected and accepted cases first.
Model the transition in Domain.
Add the typed command and handler in Application.
Define the smallest port, implement it in Infrastructure and expose the
operation in the chosen Host.
Wire the handler at composition.

## Trade-offs

Large aggregates simplify checks but increase write conflicts.

## Verification Signals

Compare restoration with a fresh event replay.
A second save without a transition must append no events.

## Anti-Patterns

Letting callers edit the order total separately from its lines.
