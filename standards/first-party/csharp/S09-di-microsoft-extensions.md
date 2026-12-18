---
id: S09
title: C# — Dependency Injection with Microsoft.Extensions
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S09.cs.txt
    kind: code
implements: [A13]
related: [C06]
---
# C# — Dependency Injection with Microsoft.Extensions

## Scope

Microsoft.Extensions.DependencyInjection composes a process.

## Implementation Rules

1. Register clients and stateless services at the root.
2. Scope DbContext and command handlers to one operation.
3. Validate scope capture and required options at startup.

## Good Example

[View C# example for S09](references/S09.cs.txt)

## Anti-Pattern

Calling BuildServiceProvider during registration and creating a second singleton graph.

## Verification

Resolve handlers in two scopes and compare references. Introduce a scoped dependency in a test singleton and expect validation failure.
