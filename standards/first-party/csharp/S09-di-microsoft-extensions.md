---
id: S09
title: C# — Dependency Injection with Microsoft.Extensions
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
    path: standards/first-party/csharp/references/S09.cs.txt
    kind: code
implements:
  - A13
related:
  - C06
---
# C# — Dependency Injection with Microsoft.Extensions

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A13 · Dependency Injection](../architecture/A13-dependency-injection.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S01 · Solution Layout](S01-solution-layout.md)
- [S12 · Configuration and Secrets](S12-configuration-and-secrets.md)

Microsoft.Extensions.DependencyInjection composes a
process.

## Implementation Rules

1. Register one scoped context per unit of work.
2. Bind each port to the adapter selected by the host.
3. Validate scopes and resolve closed generic chains
   inside a scope during composition tests.

## Good Example

A singleton worker takes a scope factory.
Each delivery obtains its own async scope and awaits the
handler before disposal.
Running two deliveries concurrently requires two contexts.

[View C# example for S09](references/S09.cs.txt)

### Two deliveries in parallel

#### Arrange

Instrument the scoped transaction object with a test
identity.
Resolve the handler and repository within one delivery.

#### Exercise the boundary

Hold the first delivery open while starting a second.
Cancel the first during an awaited store call.

#### Inspect the outcome

The first scope releases its resources independently.
Both components in the second scope still share their own
active transaction.

### A13 · Dependency Injection

An outbox host needs messaging and storage.
An account administration worker needs the provider
client.
Build both dependency graphs without opening a network
connection.
Create the producer on first use.

Validate each host independently with its own settings.
Removing the provider secret from the outbox host must not
prevent startup.

### Review against A13

List each process and the resources it owns.
Allocate long-lived pools once, per-operation state within
the operation, and short-lived handlers at composition.

Explicit constructors expose dependencies at the cost of
additional wiring.

### Regression check

Resolve handlers in two scopes and compare references.
Introduce a scoped dependency in a test singleton and
expect validation failure.

## Anti-Pattern

Calling BuildServiceProvider during registration and
creating a second singleton graph.

## Verification

Simulate a constructor failure after opening a scope. Check that earlier
disposable services are released. Resolve the same handler in a fresh scope
to prove that the failure did not poison a shared instance.

Compare context identities within and across scopes.
Fail the test if resolving a handler from the root
silently retains a scoped dependency.
