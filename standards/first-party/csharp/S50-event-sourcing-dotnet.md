---
id: S50
title: C# — Event Sourcing .NET
audience: [developer, code-review]
languages: [csharp]
technologies: []
tier: highload
maturity: reference
evidence:
  - repo: PVMalove/agent-harness-next
    path: standards/first-party/csharp/references/S50.cs.txt
    kind: code
implements: [A62]
related: [C06]
---
# C# — Event Sourcing .NET

## Scope

A .NET aggregate rebuilds from an event stream.

## Implementation Rules

1. Append with an expected revision and enforce uniqueness in SQL Server or PostgreSQL.
2. Apply historical events without emitting new ones.
3. Save the projection revision with the view.

## Good Example

[View C# example for S50](references/S50.cs.txt)

## Anti-Pattern

Assuming SQL Server read committed snapshot isolation alone prevents concurrent appends at one revision.

## Verification

Race two appends with identical expected revision. Require one conflict and compare a replayed projection with the live watermark.
