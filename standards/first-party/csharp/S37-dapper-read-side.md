---
id: S37
title: C# — Read Queries with Dapper
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S37.cs.txt
    kind: code
implements: [A05]
related: [C06]
---
# C# — Read Queries with Dapper

## Scope

A measured read path needs hand-written SQL.

## Implementation Rules

1. Use EF projections by default.
2. When a Dapper projection materially improves the plan, keep parameterized SQL in one read adapter and obtain a read-only connection from a factory.

## Good Example

[View C# example for S37](references/S37.cs.txt)

## Anti-Pattern

Interpolating a filter into SQL or executing a state change inside a query handler.

## Verification

Compare latency and result equivalence against EF Core on the same data. Run the query with write permissions revoked.
