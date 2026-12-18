---
id: S45
title: C# — EF Core Read Replicas
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S45.cs.txt
    kind: code
implements: [A57]
related: [C06]
---
# C# — EF Core Read Replicas

## Scope

EF Core reads from a PostgreSQL replica.

## Implementation Rules

1. Use separate NpgsqlDataSource instances and create the context after choosing a route.
2. Require fresh lag evidence and reserve primary fallback capacity.
3. Keep transactions on one source.

## Good Example

[View C# example for S45](references/S45.cs.txt)

## Anti-Pattern

Switching a tracking DbContext to a follower after a write.

## Verification

Inject missing or stale lag and exhaust fallback quota. Check controlled rejection and primary routing for immediate read-after-write.
