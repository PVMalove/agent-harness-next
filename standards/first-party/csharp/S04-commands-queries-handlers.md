---
id: S04
title: C# — Commands, Queries and Handlers
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S04.cs.txt
    kind: code
implements: [A05]
related: [C06]
---
# C# — Commands, Queries and Handlers

## Scope

A service uses local CQRS.

## Implementation Rules

1. Route each operation to a typed ICommandHandler or IQueryHandler.
2. Register concrete handlers and decorators in the composition root.
3. Keep transport DTOs outside handlers.

## Good Example

[View C# example for S04](references/S04.cs.txt)

## Anti-Pattern

Adding a reflection dispatcher and a mediator dependency to call a single local handler.

## Verification

Resolve each closed handler type once. Confirm the query path works without a write connection.
