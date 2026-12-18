---
id: S32
title: C# — Strongly Typed IDs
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
    path: standards/first-party/csharp/references/S32.cs.txt
    kind: code
implements:
  - A04
related:
  - C06
---
# C# — Strongly Typed IDs

## Scope

Different aggregate identifiers share a primitive
representation.

## Implementation Rules

1. Give each identity its own type.
2. Reject empty GUIDs at the creation boundary.
3. Configure provider conversion in infrastructure
   and preserve the same canonical value on round
   trip.

## Good Example

A customer ID and order ID may have identical bytes.
Their types keep a caller from passing the customer
key to an order lookup by accident.

[View C# example for S32](references/S32.cs.txt)

### Restoring a reservation

#### Arrange

Persist a snapshot with five available units at
revision ten.
Append a reservation of two at revision eleven.

#### Exercise the boundary

Restore through eleven and reject a request for
four.
Save the aggregate without further changes.

#### Inspect the outcome

Expect three units, revision eleven and no new
events.
A revision increment indicates that restoration or
rejection entered the pending list.

### A04 · Domain Model

Create validates new input.
Restore reads a snapshot and an optional event tail.
A transition validates the current state before it
appends a pending event.
Drain pending events into the transaction once.

Compare restoration with a fresh event replay.
A second save without a transition must append no
events.

### Review against A04

Classify each field as identity, immutable value or
mutable aggregate state.
Keep creation, restoration and event application as
distinct operations.

Large aggregates simplify checks but increase write
conflicts.

### Regression check

Round-trip an ID through the provider.
Confirm a customer ID cannot bind to the order
parameter and reject default(OrderId).

## Anti-Pattern

Accepting two positional Guid arguments and relying
on reviewers to detect a swap.

## Verification

Test an empty input, a valid round trip through the
provider and equality after reloading into a
separate context.
