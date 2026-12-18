---
id: S56
title: C# — Architecture Tests with Reflection
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S56.cs.txt
    kind: code
implements: [A17]
related: [C16]
---
# C# — Architecture Tests with Reflection

## Scope

An xUnit test guards boundaries across .NET assemblies.

## Implementation Rules

1. Inspect assembly references using System.Reflection.
2. Keep web framework dependencies out of workers, validate scopes on build and inject TimeProvider for time-dependent behavior.

## Good Example

[View C# example for S56](references/S56.cs.txt)

## Anti-Pattern

Checking only namespace spelling while a project reference imports a web framework transitively.

## Verification

Run the fixture against a violating assembly. Inspect the resolved dependency graph as well and activate handlers with ValidateOnBuild and ValidateScopes.
