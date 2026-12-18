---
id: S20
title: C# — DTO Validation
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S20.cs.txt
    kind: code
implements: [A28, A07]
related: [C06]
---
# C# — DTO Validation

## Scope

A C# transport record enters a command handler.

## Implementation Rules

1. Validate request shape and bounds with FluentValidation or Data Annotations before mapping.
2. Keep domain invariant checks independent of transport validation.

## Good Example

[View C# example for S20](references/S20.cs.txt)

## Anti-Pattern

Allowing a client to set the authenticated tenant or a persistence status through model binding.

## Verification

Test missing IDs and both quantity bounds. Check invalid input returns field errors without invoking storage.
