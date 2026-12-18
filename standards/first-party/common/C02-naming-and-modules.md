---
id: C02
title: Naming and Modules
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
  - A03
  - A05
---
# Naming and Modules

## Scope

[N01 · System Design Reading Map](../architecture/navigation/N01-reading-map.md)

- [A03 · Layers and Dependency Rule](../architecture/A03-layers-and-dependency-rule.md)
- [A05 · Local CQRS](../architecture/A05-cqrs-local.md)

Name a use case so a maintainer can locate its contract, handler,
endpoint and tests from one operation name.

## Implementation Rules

1. Choose a business verb for a command and the view name for a query.
2. Keep the same stem across files.
3. Use the capability name for a port and the provider name for an
   implementation.
4. Match the language's native naming conventions.

## Good Example

Place ReserveStock and ReserveStockHandler in reservation.
Let StockRepository describe the contract and PostgresStockRepository
describe its adapter.

```text
command: ReserveStock
handler: ReserveStockHandler
query: GetAvailableStock
port: StockRepository
adapter: PostgresStockRepository
```

### Adding a second feature

#### Arrange

Find the command, validator, handler and tests for one operation.
Add a related query returning a different view.

#### Exercise the boundary

Keep query-only projections with the query.
Share a value object only when both operations enforce the same
invariant.

#### Inspect the outcome

Review the changed imports.
Deleting the query should leave the command buildable and its validation
tests unchanged.

### A03 · Layers and Dependency Rule

A repository contract can belong to the domain when the aggregate owns
the abstraction.
Application-specific readers and integration ports belong to
Application.
Neither boundary may expose an ORM session, transport DTO or provider
exception as its protocol.
A host must not import a sibling host.
Use the host-neutral telemetry package for non-web processes.

Fail the build if a domain import reaches infrastructure, even through a
barrel module.

### A05 · Local CQRS

A deactivation command returns an operation ID.
A status query accepts that ID and returns the current view.
Neither operation needs a broker or a mediator for local dispatch.

Trace the query dependency graph.
Reject an import of a write repository, commit path or outbox publisher
in the read path.

## Anti-Pattern

A Manager in utils accepts a mode flag for both reads and writes.

## Verification

Search for RequestDeactivation.
Check that its command, handler, validator, endpoint and tests are
discoverable and that a status lookup has a separate query name.
