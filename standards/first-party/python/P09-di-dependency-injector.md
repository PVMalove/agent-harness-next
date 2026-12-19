---
id: P09
title: Python — Composition with Dependency Injector
audience:
  - developer
  - code-review
languages:
  - python
technologies: []
tier: core
maturity: example
evidence:
  - repo: agent-harness-next
    path: standards/first-party/python/references/P09.py.txt
    kind: code
implements:
  - A13
related:
  - C06
---
# Python — Composition with Dependency Injector

## Scope

[N03 · Python Implementation Reading Map](navigation/N03-reading-map.md)

- [A13 · Dependency Injection](../architecture/A13-dependency-injection.md)
- [P01 · Project Layout](P01-project-layout.md)
- [P12 · Configuration with Pydantic Settings](P12-settings-pydantic-settings.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)

A service uses dependency-injector for composition.

## Implementation Rules

1. Keep the composition module under hosts.
2. Define a container per process graph and limit wiring to its entry
   points.
3. Register Resource providers for async pools and clients.
4. Create repositories, sessions and handlers with the lifetime of their
   operation.
5. Initialize resources in lifespan and shut them down even on startup
   failure.

## Good Example

A shared engine supports concurrent handlers with independent sessions.
A provider override in a test substitutes the external service without
modifying the application module.
Unwire the container during teardown to prevent cross-test leakage.

[View Python example for P09](references/P09.py.txt)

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

### A13 · Dependency Injection

Wire providers in the Python composition root.
Use a provider factory for per-operation state
and an explicit resource lifetime for shared
clients.

Override the repository in one fixture and reset
the override on exit. Resolve the next handler
and verify its dependencies are fresh.

### Review against A13

List each process and the resources it owns.
Allocate long-lived pools once, per-operation state within the
operation, and short-lived handlers at composition.

Explicit constructors expose dependencies at the cost of additional
wiring.

### Regression check

Override the pool provider in a test.
Create two handlers, compare lifetimes and verify one shutdown call.

## Anti-Pattern

Binding a singleton handler to a session that closes after the first
request.

## Verification

Override a provider for one test and restore the original provider in
teardown. Start the next request with a fresh graph and verify that neither
the override nor its open resources survived.

Start the same host twice in one test process and check each resource
closes once.
Resolve two handlers concurrently.
Compare their sessions and verify a worker can start without
API-specific configuration.
