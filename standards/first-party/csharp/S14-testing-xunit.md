---
id: S14
title: C# — Service Tests with xUnit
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
    path: standards/first-party/csharp/references/S14.cs.txt
    kind: code
implements:
  - A17
related:
  - C06
---
# C# — Service Tests with xUnit

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)
- [C06 · Standards Review Checklist](../common/C06-standards-review-checklist.md)
- [S15 · Quality Gate](S15-quality-gate.md)
- [S21 · Service Roles in Docker Compose](S21-docker-compose-dotnet-services.md)

An xUnit suite validates application boundaries.

## Implementation Rules

1. Put pure invariant tests in the domain project.
2. Exercise application decorators through the
   registered handler.
3. Reserve real database and HTTP fixtures for adapter
   contracts.

## Good Example

Use separate scopes for setup, execution and assertions.
A tracked entity left in the arrange context can conceal
a missing SaveChanges call.

[View C# example for S14](references/S14.cs.txt)

### Catching a missing commit

#### Arrange

Arrange a persisted aggregate through a fixture and
invoke its handler in a separate scope.

#### Exercise the boundary

Suppress the commit in a test double or mutation.
Compare the returned response with a fresh database
read.

#### Inspect the outcome

An invariant test may still pass.
The adapter test must detect missing durable state
without depending on test order.

### A17 · Testing Strategy

Make boundaries executable.
Inspect imports or assembly references, validate each
host's dependency graph and include a deliberately
invalid fixture to prove the check detects the breach.

Run the domain suite with external clients absent.
Run the integration case against the target database
engine, including the provider-specific concurrency
conflict.

### Review against A17

Classify each rule by the lowest level that can disprove
it.
Use pure tests for aggregate transitions, a real
provider for SQL semantics, loopback HTTP for binding
and a cross-service test for delivery.

A small integration suite takes longer per case but
catches mapping errors that mocks hide.

### Regression check

Run database tests in parallel with isolated data and
confirm an intentional forbidden reference fails the
architecture check.

## Anti-Pattern

Using EF Core InMemory to prove relational constraints
or transaction rollback.

## Verification

Repeat the test in parallel with unique keys.
Check persisted state from a new connection and release
all fixtures after a failing assertion.
