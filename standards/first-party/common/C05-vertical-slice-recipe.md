---
id: C05
title: Vertical Slice Recipe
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
    path: standards/first-party/common/references/C05.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/common/references/C05.cs.txt
    kind: code
implements:
  - A04
  - A09
---
# Vertical Slice Recipe

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A04 · Domain Model](../architecture/A04-domain-model.md)
- [A09 · Unit of Work](../architecture/A09-unit-of-work.md)

Implement one behavior across the existing three zones.

## Implementation Rules

1. Write the rejected and accepted cases first.
2. Model the transition in Domain.
3. Add the typed command and handler in Application.
4. Define the smallest port, implement it in Infrastructure and expose
   the operation in the chosen Host.
5. Wire the handler at composition.

## Good Example

For CancelOrder, reject a shipped order in the aggregate.
Commit the cancellation and its event together.
Return the registered conflict code for rejection.

[Python](references/C05.py.txt) · [C#](references/C05.cs.txt)

### Cancellation races with shipment

#### Arrange

Load the same unshipped order in two independent scopes.
Prepare a cancellation command in the first scope and allow shipment to
commit in the second.

#### Exercise the boundary

Resume cancellation using the earlier version.
Inspect the conflict path and repeat the command against current state.
Compare the response with the result of cancelling an unshipped control
order.

#### Inspect the outcome

The shipped order retains its shipment and produces no cancellation
event.
The control order has one committed cancellation and one corresponding
outgoing record.
Check these facts through a fresh reader.

### A04 · Domain Model

Create validates new input.
Restore reads a snapshot and an optional event tail.
A transition validates the current state before it appends a pending
event.
Drain pending events into the transaction once.

Compare restoration with a fresh event replay.
A second save without a transition must append no events.

### A09 · Unit of Work

For checkout, read a snapshot, close the read scope, request all quotes
in one call and open a new write scope.
Lock and compare the cart revision.
Persist order, replay key, cart and outbox together.

Block the quote service and sample active database transactions.
The waiting call must hold no write lock.
Edit the cart during the wait and reject stale quotes.

### Review against A04

Classify each field as identity, immutable value or mutable aggregate
state.
Keep creation, restoration and event application as distinct operations.

Large aggregates simplify checks but increase write conflicts.

## Anti-Pattern

Shipping a controller and database column before deciding which states
permit cancellation.

## Verification

Verify rejection leaves state and outbox untouched.
Observe a successful commit through a fresh connection, then replay the
same input and inspect delivery.
Keep the public response independent of storage types.
