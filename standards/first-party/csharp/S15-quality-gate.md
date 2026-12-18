---
id: S15
title: C# — Quality Gate
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S15.cs.txt
    kind: code
related: [C07]
---
# C# — Quality Gate

## Scope

A .NET solution enters CI.

## Implementation Rules

1. Enable nullable analysis and project analyzers.
2. Restore the pinned graph, verify formatting, build with warnings as errors and run tests on that build.

## Good Example

[View C# example for S15](references/S15.cs.txt)

## Anti-Pattern

Suppressing nullable warnings across a project to silence one uninitialized property.

## Verification

Use a solution with committed lockfiles. Inject a nullable dereference in a fixture and verify the build fails before tests.
