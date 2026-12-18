---
id: S32
title: C# — Strongly Typed IDs
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S32.cs.txt
    kind: code
implements: [A04]
related: [C06]
---
# C# — Strongly Typed IDs

## Scope

Different aggregate identifiers share a primitive representation.

## Implementation Rules

1. Use distinct readonly record structs.
2. Reject empty IDs at input boundaries and configure explicit EF Core conversions for storage.

## Good Example

[View C# example for S32](references/S32.cs.txt)

## Anti-Pattern

Accepting two positional Guid arguments and relying on reviewers to detect a swap.

## Verification

Round-trip an ID through the provider. Confirm a customer ID cannot bind to the order parameter and reject default(OrderId).
