---
id: A01
title: Bounded Contexts
audience: [architect, code-review]
languages: [any]
technologies: []
tier: core
maturity: example
evidence:
  - repo: PVMalove/agent-harness-next
    path: issues/834
    kind: spec
related: [A37]
---
# Bounded Contexts

## Scope

A business term has different meanings in two workflows.

## Normative Rules

1. Assign each invariant to one owner.
2. Split a service only when ownership, release cadence or isolation requires it.

## Boundary Constraints

Only Inventory can reserve stock. Orders can request a reservation by ID.

## Example

```text
Orders -> Inventory.Reserve(sku, quantity, request_id)
Inventory -> Orders.StockReserved(reservation_id)
```

## Trade-offs

Separate deployment adds network failures and reconciliation work.

## Verification Signals

Trace two concurrent checkouts for the last unit. Only one reservation succeeds.

## Anti-Patterns

Treating each background worker as a bounded context.
