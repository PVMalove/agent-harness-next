---
id: S30
title: C# — Modular Monolith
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
    path: standards/first-party/csharp/references/S30.cs.txt
    kind: code
implements:
  - A37
related:
  - C06
---
# C# — Modular Monolith

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A37 · Modular Monolith](../architecture/A37-modular-monolith.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S01 · Solution Layout](S01-solution-layout.md)
- [S09 · Dependency Injection with Microsoft.Extensions](S09-di-microsoft-extensions.md)

A modular monolith shares one .NET process.

## Implementation Rules

1. Expose a public module contract and keep implementation types
   internal where practical.
2. Give each module a composition entry point and ownership of
   its persistence model.
3. Route cross-module operations through contracts.

## Good Example

A checkout module requests a quote from pricing.
It stores the accepted amount without joining the private
pricing tables or resolving their DbContext.

[View C# example for S30](references/S30.cs.txt)

### Splitting a module

#### Arrange

List every table touched by a checkout request and assign each
table to a module.
Identify cross-module writes.

#### Exercise the boundary

Replace a direct pricing write with an operation exposed by
pricing.
Trace what must remain atomic before considering extraction.

#### Inspect the outcome

Run checkout against a contract substitute.
Any remaining private table access or shared transaction is an
explicit extraction dependency.

### A37 · Modular Monolith

Expose synchronous capabilities through PublicApi and facts
through IntegrationEvents.
To extract a module later, replace the public adapter and move
its owned data without changing callers' domain models.

Inspect module project references and SQL access.
Block direct references to a sibling's persistence or
migrations, including references introduced through shared
libraries.

### Review against A37

Keep one deployment when modules can share failure and release
boundaries.
Give each module its own schema, settings, entry points,
application code and domain rules.

Local calls reduce network overhead but share failure and
release boundaries.

### Regression check

Inspect project references for forbidden infrastructure edges.
Replace IBillingQueries with a fake and start the consuming
module.

## Anti-Pattern

Referencing Billing.Infrastructure from Orders to join another
module’s DbSet.

## Verification

Build a dependency test for internal module assemblies.
Replace the quote adapter in a host test and check checkout
behavior without pricing storage.
