---
id: S14
title: C# — Service Tests with xUnit
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S14.cs.txt
    kind: code
implements: [A17]
related: [C06]
---
# C# — Service Tests with xUnit

## Scope

An xUnit suite validates application boundaries.

## Implementation Rules

1. Use fast domain tests and isolated Testcontainers fixtures for provider semantics.
2. Verify assembly dependencies with reflection and reserve full HTTP tests for public behavior.

## Good Example

[View C# example for S14](references/S14.cs.txt)

## Anti-Pattern

Using EF Core InMemory to prove relational constraints or transaction rollback.

## Verification

Run database tests in parallel with isolated data and confirm an intentional forbidden reference fails the architecture check.
