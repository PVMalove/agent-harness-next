---
id: A01
title: Bounded Contexts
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
  - A37
---
# Bounded Contexts

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [N02 · Technology and Operations Reading Map](navigation/N02-reading-map.md)
- [A02 · Repository Layout](A02-repository-layout.md)
- [A03 · Layers and Dependency Rule](A03-layers-and-dependency-rule.md)
- [A37 · Modular Monolith](A37-modular-monolith.md)

A business term has different meanings in two workflows.

## Normative Rules

1. Draw the transaction boundary before choosing a deployment
   boundary.
2. Give each command one state owner and list the facts other
   contexts may consume.

## Boundary Constraints

Order stores the agreed price and requests a reservation.
Inventory owns available quantity and decides whether to
reserve.
A new reservation worker still belongs to Inventory.

## Example

```text
Orders -> Inventory.Reserve(sku, quantity, request_id)
Inventory -> Orders.StockReserved(reservation_id)
```

### Last item in two carts

#### Arrange

Give two orders distinct request IDs and the same SKU.
Start with one available unit.

#### Exercise the boundary

Let both submit before either sees a reply.
Delay delivery of the winning reservation event.

#### Inspect the outcome

Reconcile by reservation ID.
The winner owns one reservation, the other order records
rejection and the inventory ledger balances.

### A37 · Modular Monolith

Expose synchronous capabilities through PublicApi and facts
through IntegrationEvents.
To extract a module later, replace the public adapter and move
its owned data without changing callers' domain models.

Inspect module project references and SQL access.
Block direct references to a sibling's persistence or
migrations, including references introduced through shared
libraries.

### Design review

Assign each invariant to one owner.
Split a service only when ownership, release cadence or
isolation requires it.

Only Inventory can reserve stock.
Orders can request a reservation by ID.

Trace two concurrent checkouts for the last unit.
Only one reservation succeeds.

## Trade-offs

Separate deployment adds network failures and reconciliation
work.

## Verification Signals

Trace the rejected reservation back to Order.
Verify that no Order process can modify the stock table.

## Anti-Patterns

Treating each background worker as a bounded context.
