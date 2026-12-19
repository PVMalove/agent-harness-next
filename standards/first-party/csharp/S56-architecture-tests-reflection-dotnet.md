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
  - repo: agent-harness-next
    path: standards/first-party/csharp/references/S56.cs.txt
    kind: code
implements:
  - A17
related:
  - C16
---
# C# — Architecture Tests with Reflection

## Scope

[N04 · C# Implementation Reading Map](navigation/N04-reading-map.md)

- [A17 · Testing Strategy](../architecture/A17-testing-strategy.md)
- [S01 · Solution Layout](S01-solution-layout.md)
- [S09 · Dependency Injection with Microsoft.Extensions](S09-di-microsoft-extensions.md)
- [C16 · Architecture Guardrails Checklist](../common/C16-architecture-guardrails-checklist.md)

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

### Unused references in a domain assembly

#### Arrange

Build a fixture with a domain project and a host
project.
Add an unused project reference from the domain to the
host, with no reverse reference in the fixture.

#### Exercise the boundary

Run the project graph rule and the compiled reference
rule separately.
Then expose one host type from a domain method
signature, rebuild and repeat.

#### Inspect the outcome

The project rule catches both revisions.
Reflection may only see the second violation because
unused references can disappear during compilation.
Confirm the diagnostic includes the offending assembly
names and excludes unrelated test dependencies.

### A17 · Testing Strategy

Load the compiled worker assembly and inspect
direct references with GetReferencedAssemblies.
Walk a separate dependency graph when the policy
covers transitive edges.

Add a forbidden dependency through an
intermediate project. Verify the graph check
catches the case missed by the direct reference
assertion.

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
Enable ValidateOnBuild and ValidateScopes for container checks.
Create a test scope and resolve each closed handler with
GetRequiredService to exercise constructor and factory code.
Use test adapters for external dependencies and dispose the scope.

## Anti-Pattern

Checking only namespace spelling while a project
reference imports a web framework transitively.

## Verification

Introduce a known forbidden edge in a fixture.
Confirm the test fails with its source and target and
also fails when discovery finds no assemblies.
