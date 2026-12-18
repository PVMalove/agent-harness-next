---
id: S03
title: C# — Result Type
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S03.cs.txt
    kind: code
implements: [A06]
related: [C06]
---
# C# — Result Type

## Scope

A command can fail for an expected business reason.

## Implementation Rules

1. Use a typed Result and stable Error codes.
2. Keep technical exceptions distinct from domain failures.
3. Translate results at the transport boundary.

## Good Example

[View C# example for S03](references/S03.cs.txt)

## Anti-Pattern

Catching a database timeout and returning a product_missing error.

## Verification

Verify both result branches and check that a failing repository produces the technical failure response.
