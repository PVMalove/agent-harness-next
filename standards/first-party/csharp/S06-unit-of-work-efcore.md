---
id: S06
title: C# — Unit of Work with EF Core
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S06.cs.txt
    kind: code
implements: [A09]
related: [C06]
---
# C# — Unit of Work with EF Core

## Scope

A command stages persistence and outbox records.

## Implementation Rules

1. Use one scoped DbContext as the unit of work or wrap it behind IUnitOfWork.
2. Commit entity changes and durable outbox intent atomically.
3. Run optional local callbacks after commit.

## Good Example

[View C# example for S06](references/S06.cs.txt)

## Anti-Pattern

Calling SaveChanges inside each repository and publishing before the final save.

## Verification

Force an outbox constraint violation and read through a new context. Neither the order nor event may exist.
