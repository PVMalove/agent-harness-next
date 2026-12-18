---
id: S05
title: C# — EF Core Persistence
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S05.cs.txt
    kind: code
implements: [A08]
related: [C06]
---
# C# — EF Core Persistence

## Scope

EF Core persists aggregate data.

## Implementation Rules

1. Keep mappings in IEntityTypeConfiguration classes.
2. Map owned values explicitly and declare a concurrency token.
3. Check affected rows when a bulk operation bypasses tracking.

## Good Example

[View C# example for S05](references/S05.cs.txt)

## Anti-Pattern

Assuming ExecuteUpdate automatically checks the tracked version or refreshes loaded entities.

## Verification

Save conflicting changes from two contexts. Verify version advancement, a rejected stale write and fresh reads after a bulk update.
