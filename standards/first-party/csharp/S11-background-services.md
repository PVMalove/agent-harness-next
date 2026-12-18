---
id: S11
title: C# — Background Services
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S11.cs.txt
    kind: code
implements: [A12]
related: [C06]
---
# C# — Background Services

## Scope

A BackgroundService executes scoped jobs.

## Implementation Rules

1. Create an async scope per iteration and pass the stopping token to waits and handlers.
2. Stop intake before disposal and avoid starting work in the constructor.

## Good Example

[View C# example for S11](references/S11.cs.txt)

## Anti-Pattern

Injecting one scoped DbContext into a singleton hosted service.

## Verification

Stop during a batch and verify the scope is disposed and incomplete work can be reclaimed.
