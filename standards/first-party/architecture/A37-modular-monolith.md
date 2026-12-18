---
id: A37
title: Modular Monolith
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
  - A01
---
# Modular Monolith

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A01 · Bounded Contexts](A01-bounded-contexts.md)

Related domains can share one release and process.

## Normative Rules

1. Keep one deployment when modules can share failure and release
   boundaries.
2. Give each module its own schema, settings, entry points, application
   code and domain rules.

## Boundary Constraints

Expose synchronous capabilities through PublicApi and facts through
IntegrationEvents.
To extract a module later, replace the public adapter and move its owned
data without changing callers' domain models.

## Example

```text
Billing.PublicApi <- Orders.Application
Billing.IntegrationEvents -> Orders.Inbox
Billing.Infrastructure -> billing schema only
```

### Splitting a module

#### Arrange

List every table touched by a checkout request and assign each table to
a module.
Identify cross-module writes.

#### Exercise the boundary

Replace a direct pricing write with an operation exposed by pricing.
Trace what must remain atomic before considering extraction.

#### Inspect the outcome

Run checkout against a contract substitute.
Any remaining private table access or shared transaction is an explicit
extraction dependency.

### S30 · C# — Modular Monolith

Expose a public module contract and keep implementation types internal
where practical.
Give each module a composition entry point and ownership of its
persistence model.
Route cross-module operations through contracts.

### A01 · Bounded Contexts

Order stores the agreed price and requests a reservation.
Inventory owns available quantity and decides whether to reserve.
A new reservation worker still belongs to Inventory.

Trace the rejected reservation back to Order.
Verify that no Order process can modify the stock table.

### Design review

Give each module its own domain, application, infrastructure,
presentation and schema.
Publish a narrow PublicApi and version integration events.

Only a module can reference its infrastructure.
Keep configuration and migrations within that module.

Remove an optional module from composition.
Check unrelated modules compile without its persistence types.

## Trade-offs

Local calls reduce network overhead but share failure and release
boundaries.

## Verification Signals

Inspect module project references and SQL access.
Block direct references to a sibling's persistence or migrations,
including references introduced through shared libraries.

## Anti-Patterns

Joining another module’s private tables from a request handler.
