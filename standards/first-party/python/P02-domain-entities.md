---
id: P02
title: Python — Domain Entities
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/python/references/P02.py.txt
    kind: code
implements:
  - A04
related:
  - C06
---
# Python — Domain Entities

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A04 · Domain Model](../architecture/A04-domain-model.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [P03 · Result Type](P03-result-type.md)
- [P04 · Commands, Queries and Handlers](P04-commands-queries-handlers.md)

An entity owns identity and emits domain events.

## Implementation Rules

1. Keep the aggregate and value types in core/domain.
2. Compare entities by their typed identity and compare immutable
   values by their contents.
3. Validate creation before assigning identity or collecting an event.
4. Reconstitute existing state without calling the new-entity
   transition.
5. Return a typed failure on an invalid operation.

## Good Example

Reserve a positive quantity by checking availability before mutation.
An accepted transition changes the count and records one pending
event.
A rejected command preserves the original state and pending events.

[View Python example for P02](references/P02.py.txt)

### Restoring a reservation

#### Arrange

Persist a snapshot with five available units at revision ten.
Append a reservation of two at revision eleven.

#### Exercise the boundary

Restore through eleven and reject a request for four.
Save the aggregate without further changes.

#### Inspect the outcome

Expect three units, revision eleven and no new events.
A revision increment indicates that restoration or rejection entered
the pending list.

### A04 · Domain Model

Create validates new input.
Restore reads a snapshot and an optional event tail.
A transition validates the current state before it appends a pending
event.
Drain pending events into the transaction once.

Compare restoration with a fresh event replay.
A second save without a transition must append no events.

### Review against A04

Classify each field as identity, immutable value or mutable aggregate
state.
Keep creation, restoration and event application as distinct
operations.

Large aggregates simplify checks but increase write conflicts.

### Regression check

Restore stock from a saved count.
Check that a rejected reservation leaves both the count and event list
unchanged.

## Anti-Pattern

Appending a reservation event before checking available stock.

## Verification

Rehydrate a stored product and inspect its pending events before any
change.
Apply an accepted and a rejected reservation.
Verify one event and compare identity across two independently loaded
instances.
