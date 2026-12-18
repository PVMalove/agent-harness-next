---
id: S35
title: C# — ASP.NET Core API Versioning
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S35.cs.txt
    kind: code
implements: [A41]
related: [C06]
---
# C# — ASP.NET Core API Versioning

## Scope

An ASP.NET Core API supports two contract generations.

## Implementation Rules

1. Choose one explicit version reader with Asp.Versioning.
2. Group OpenAPI descriptions by version and publish deprecation metadata.
3. Keep old field semantics through the support period.

## Good Example

[View C# example for S35](references/S35.cs.txt)

## Anti-Pattern

Moving a field from integer to string under the same supported contract.

## Verification

Generate each Swagger group. Compare old client fixtures against version 1 and check unsupported versions fail explicitly.
