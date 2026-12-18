---
id: S12
title: C# — Configuration and Secrets
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S12.cs.txt
    kind: code
implements: [A14, A24]
related: [C06]
---
# C# — Configuration and Secrets

## Scope

A .NET host reads configuration from several providers.

## Implementation Rules

1. Bind typed options and validate them on startup.
2. Keep credentials in development user secrets or a protected deployment provider.
3. Exclude secret values from diagnostics.

## Good Example

[View C# example for S12](references/S12.cs.txt)

## Anti-Pattern

Committing connection credentials in appsettings.Production.json or logging the complete bound object.

## Verification

Override Delivery__BatchSize with zero. Confirm startup fails before serving and the error includes only the setting name.
