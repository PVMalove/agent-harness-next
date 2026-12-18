---
id: S02
title: C# — Domain Entities
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S02.cs.txt
    kind: code
implements: [A04]
related: [C06]
---
# C# — Domain Entities

## Scope

A C# aggregate owns mutable state.

## Implementation Rules

1. Use a class for identity and immutable records for values.
2. Validate factory input before construction and raise events only after successful transitions.

## Good Example

[View C# example for S02](references/S02.cs.txt)

## Anti-Pattern

Letting callers set Available and publish a reservation independently.

## Verification

Reserve the last unit twice. Check one event, no negative stock and no creation event during rehydration.
