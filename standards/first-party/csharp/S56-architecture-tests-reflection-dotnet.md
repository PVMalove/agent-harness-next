---
id: S56
title: C# — Architecture Tests with Reflection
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
    path: standards/first-party/csharp/references/S56.cs.txt
    kind: code
implements:
  - A17
related:
  - C16
---
# C# — Architecture Tests with Reflection

## Scope

An xUnit test guards boundaries across .NET assemblies.

## Implementation Rules

1. Select assemblies through explicit marker types.
2. Enumerate forbidden references by layer and report
   both sides of every violation.
3. Add project graph checks for unused references absent
   from emitted metadata.

## Good Example

A domain project can reference a web package without
emitting a type reference until someone uses it.
Verify both the build graph and the compiled assembly.

[View C# example for S56](references/S56.cs.txt)

### Changing the persistence provider

#### Arrange

List the public signatures reached from a command
handler.
Include nested types in results and exceptions.

#### Exercise the boundary

Substitute a second store implementation in composition.
Check whether any handler now needs a provider import.

#### Inspect the outcome

Compile the application alone.
If a query exposes a provider expression, replace it
with a named query contract and test both adapters.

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

Run the fixture against a violating assembly.
Inspect the resolved dependency graph as well and
activate handlers with ValidateOnBuild and
ValidateScopes.

## Anti-Pattern

Checking only namespace spelling while a project
reference imports a web framework transitively.

## Verification

Introduce a known forbidden edge in a fixture.
Confirm the test fails with its source and target and
also fails when discovery finds no assemblies.
