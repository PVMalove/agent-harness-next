---
id: A13
title: Dependency Injection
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
    path: standards/first-party/architecture/references/A13.py.txt
    kind: code
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/architecture/references/A13.cs.txt
    kind: code
related:
  - A20
---
# Dependency Injection

## Scope

[N01 · System Design Reading Map](navigation/N01-reading-map.md)

- [A20 · Hexagonal Ports and Adapters](A20-hexagonal-ports-and-adapters.md)

A process constructs clients, handlers and per-operation resources.

## Normative Rules

1. List each process and the resources it owns.
2. Allocate long-lived pools once, per-operation state within the
   operation, and short-lived handlers at composition.

## Boundary Constraints

An outbox host needs messaging and storage.
An account administration worker needs the provider client.
Build both dependency graphs without opening a network connection.
Create the producer on first use.

## Example

[Python](references/A13.py.txt) · [C#](references/A13.cs.txt)

### Two deliveries in parallel

#### Arrange

Instrument the scoped transaction object with a test identity.
Resolve the handler and repository within one delivery.

#### Exercise the boundary

Hold the first delivery open while starting a second.
Cancel the first during an awaited store call.

#### Inspect the outcome

The first scope releases its resources independently.
Both components in the second scope still share their own active
transaction.

### S09 · C# — Dependency Injection with Microsoft.Extensions

Register one scoped context per unit of work.
Bind each port to the adapter selected by the host.
Validate scopes and resolve closed generic chains inside a scope during
composition tests.

### P09 · Python — Composition with Dependency Injector

Keep the composition module under hosts.
Define a container per process graph and limit wiring to its entry
points.
Register Resource providers for async pools and clients.
Create repositories, sessions and handlers with the lifetime of their
operation.
Initialize resources in lifespan and shut them down even on startup
failure.

### C16 · Architecture Guardrails Checklist

Inspect compiled references or parsed imports.
Check Domain and Application separately, prevent sibling adapter
dependencies, isolate workers from web frameworks and validate every
host graph offline.
Inject a time source wherever time influences an outcome.

## Trade-offs

Explicit constructors expose dependencies at the cost of additional
wiring.

## Verification Signals

Validate each host independently with its own settings.
Removing the provider secret from the outbox host must not prevent
startup.

## Anti-Patterns

Resolving a database session from a global container inside an entity.
