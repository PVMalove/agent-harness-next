---
id: S07
title: C# — EF Core Migrations
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S07.cs.txt
    kind: code
implements: [A08, A27]
related: [C06]
---
# C# — EF Core Migrations

## Scope

An EF Core model evolves across releases.

## Implementation Rules

1. Generate a reviewed migration in the owning project.
2. Apply it through a single bootstrap process with DDL permissions.
3. Verify the pending model before deployment.

## Good Example

[View C# example for S07](references/S07.cs.txt)

## Anti-Pattern

Using EnsureCreated on a database managed by migrations.

## Verification

Run dotnet ef migrations has-pending-model-changes. Upgrade the previous schema and run both application versions during expansion.
