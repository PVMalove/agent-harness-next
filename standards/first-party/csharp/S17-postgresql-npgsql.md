---
id: S17
title: C# — PostgreSQL with Npgsql
audience: [developer, code-review]
languages: [csharp]
technologies: [postgresql]
tier: core
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S17.cs.txt
    kind: code
implements: [A21, A11]
related: [C06]
---
# C# — PostgreSQL with Npgsql

## Scope

Npgsql connects EF Core to PostgreSQL.

## Implementation Rules

1. Use a long-lived NpgsqlDataSource per connection policy.
2. Limit pool capacity across hosts and use a version predicate or a mapped xmin token for contested updates.

## Good Example

[View C# example for S17](references/S17.cs.txt)

## Anti-Pattern

Opening a new pool per request or persisting a session-level advisory lock across pooled borrowers.

## Verification

Race two commands with one version. Check a single success and verify any transaction advisory locks disappear after rollback.
