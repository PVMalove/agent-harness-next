---
id: S02
title: C# — Domain Entities
audience:
  - developer
  - code-review
languages:
  - csharp
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S02.cs.txt
    kind: code
implements:
  - A04
related:
  - C06
---
# C# — Domain Entities

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A04 · Domain Model](../architecture/A04-domain-model.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S03 · Result Type](S03-result-type.md)
- [S04 · Commands, Queries and Handlers](S04-commands-queries-handlers.md)

A C# aggregate owns mutable state.

## Implementation Rules

1. Create the aggregate through a factory.
2. Return an explicit domain failure for a rejected
   quantity.
3. Apply accepted events to state before exposing them to
   the unit of work.
4. Restore persisted facts without adding pending events.

## Good Example

Start with two units and reserve both.
A second request must leave the pending list and the
available balance exactly as they were after the first
call.

[View C# example for S02](references/S02.cs.txt)

### Restoring a reservation

#### Arrange

Persist a snapshot with five available units at revision
ten.
Append a reservation of two at revision eleven.

#### Exercise the boundary

Restore through eleven and reject a request for four.
Save the aggregate without further changes.

#### Inspect the outcome

Expect three units, revision eleven and no new events.
A revision increment indicates that restoration or
rejection entered the pending list.

### A04 · Domain Model

Create validates new input.
Restore reads a snapshot and an optional event tail.
A transition validates the current state before it appends
a pending event.
Drain pending events into the transaction once.

Compare restoration with a fresh event replay.
A second save without a transition must append no events.

### Review against A04

Classify each field as identity, immutable value or
mutable aggregate state.
Keep creation, restoration and event application as
distinct operations.

Large aggregates simplify checks but increase write
conflicts.

### Regression check

Reserve the last unit twice.
Check one event, no negative stock and no creation event
during rehydration.

## Anti-Pattern

Letting callers set Available and publish a reservation
independently.

## Verification

Compare the restored balance with the live instance.
Assert the failure code and the number of events before
and after each transition.
