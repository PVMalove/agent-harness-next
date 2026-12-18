---
id: S16
title: C# — Hexagonal Ports
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S16.cs.txt
    kind: code
implements: [A20]
related: [C06]
---
# C# — Hexagonal Ports

## Scope

A .NET use case calls an external store.

## Implementation Rules

1. Declare an interface inside Application that uses application values and cancellation.
2. Implement the interface in Infrastructure and wire it at startup.

## Good Example

[View C# example for S16](references/S16.cs.txt)

## Anti-Pattern

Returning an S3 SDK response from the application interface.

## Verification

Replace the adapter with a recording fake. Check cancellation propagation and reject references to the SDK from Application.
